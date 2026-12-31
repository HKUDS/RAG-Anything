"""
OMML (Office Math Markup Language) equation extraction for DOCX documents.

Word stores equations as ``<m:oMath>`` elements inside ``word/document.xml``.
When a DOCX is converted to PDF (e.g. via LibreOffice for the MinerU parser
or via Docling's native pipeline), inline math is typically rasterized to an
image or replaced with a placeholder, so the structured math content is lost
to the downstream RAG pipeline.

This module provides a zero-dependency, pure-stdlib utility to:

1. Open a DOCX as a ZIP archive,
2. Locate every ``<m:oMath>`` / ``<m:oMathPara>`` element in document order,
3. Convert each one to a LaTeX string using a recursive transformer that
   handles the most common OMML constructs (runs, fractions, scripts,
   radicals, n-ary operators, functions, delimiters, matrices, accents,
   and grouping characters), and
4. Optionally merge the extracted equations into an already-parsed
   ``content_list`` (the MinerU-compatible list of content blocks produced
   by :class:`raganything.parser.MineruParser` / :class:`DoclingParser`)
   as ``{"type": "equation", "text": "<latex>", "text_format": "latex", ...}``
   blocks so that downstream multimodal processors can index them.

The LaTeX produced by :func:`omml_to_latex` is intended to be searchable and
human-readable rather than typographically perfect; for unhandled constructs
the converter falls back to the concatenated text content of the element
rather than failing. This is deliberate: the priority for RAG is recall, not
pixel-accurate rendering.

Example
-------
>>> from raganything.omml_extractor import extract_omml_equations
>>> equations = extract_omml_equations("paper.docx")  # doctest: +SKIP
>>> for eq in equations:                              # doctest: +SKIP
...     print(eq["index"], eq["text"])
0 \\frac{a}{b}
1 \\sum_{i=1}^{n} x_{i}^{2}
"""

from __future__ import annotations

import logging
import re
import zipfile
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Union
from xml.etree import ElementTree as ET

logger = logging.getLogger(__name__)

# --- XML namespaces used in WordprocessingML / OMML ----------------------
# These are the namespace URIs declared by every Word document part. We use
# them to construct fully qualified tag names so that lookups are robust to
# arbitrary namespace prefix choices in the source XML.
NS = {
    "m": "http://schemas.openxmlformats.org/officeDocument/2006/math",
    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
}

_M = "{" + NS["m"] + "}"
_W = "{" + NS["w"] + "}"
_STRICT_M = "{http://purl.oclc.org/ooxml/officeDocument/math}"
_STRICT_W = "{http://purl.oclc.org/ooxml/wordprocessingml/main}"

# Tracked-change wrappers whose content the document no longer shows: text
# deleted with track changes on, and the old position of moved text.
_REMOVED_REVISIONS = frozenset(
    ns + tag for ns in (_W, _STRICT_W) for tag in ("del", "moveFrom")
)

# OMML "n-ary" operator characters and their LaTeX equivalents. Word stores
# the operator as a Unicode codepoint inside m:naryPr/m:chr; if the chr
# attribute is absent it defaults to the integral sign (\u222b).
_NARY_OPERATORS: Dict[str, str] = {
    "\u2211": r"\sum",  # SUMMATION
    "\u220f": r"\prod",  # PRODUCT
    "\u2210": r"\coprod",  # COPRODUCT
    "\u222b": r"\int",  # INTEGRAL
    "\u222c": r"\iint",  # DOUBLE INTEGRAL
    "\u222d": r"\iiint",  # TRIPLE INTEGRAL
    "\u222e": r"\oint",  # CONTOUR INTEGRAL
    "\u222f": r"\oiint",  # SURFACE INTEGRAL
    "\u22c3": r"\bigcup",  # N-ARY UNION
    "\u22c2": r"\bigcap",  # N-ARY INTERSECTION
    "\u2a00": r"\bigodot",
    "\u2a01": r"\bigoplus",
    "\u2a02": r"\bigotimes",
}

# A small mapping of Unicode math symbols Word likes to use in m:t runs.
# The set is intentionally minimal; anything not in the table is passed
# through unchanged so that ``\alpha`` and ``α`` both remain searchable.
_SYMBOL_TO_LATEX: Dict[str, str] = {
    "\u00b1": r"\pm",
    "\u00d7": r"\times",
    "\u00f7": r"\div",
    "\u2202": r"\partial",
    "\u2207": r"\nabla",
    "\u221a": r"\sqrt{}",  # bare radical sign (rare; m:rad handles real ones)
    "\u221e": r"\infty",
    "\u2248": r"\approx",
    "\u2260": r"\neq",
    "\u2264": r"\leq",
    "\u2265": r"\geq",
    "\u2192": r"\to",
    "\u21d2": r"\Rightarrow",
    "\u21d4": r"\Leftrightarrow",
    "\u2208": r"\in",
    "\u2209": r"\notin",
    "\u2282": r"\subset",
    "\u2286": r"\subseteq",
    "\u22c5": r"\cdot",
    "\u2026": r"\dots",
}


# --- Public API ----------------------------------------------------------


def extract_omml_equations(
    docx_path: Union[str, Path],
) -> List[Dict[str, Any]]:
    """Extract every OMML equation from a DOCX file in document order.

    Parameters
    ----------
    docx_path:
        Path to a ``.docx`` file. The file is opened read-only as a ZIP
        archive; the path itself is not modified.

    Returns
    -------
    list of dict
        One dict per equation, in document order, with the following keys:

        - ``index`` (int): zero-based position in the equation sequence.
        - ``text`` (str): LaTeX representation of the equation.
        - ``text_format`` (str): always ``"latex"``.
        - ``raw_omml`` (str): the original ``<m:oMath>`` XML, useful for
          callers that want to plug in their own converter.

    Raises
    ------
    FileNotFoundError
        If ``docx_path`` does not exist.
    ValueError
        If the file is not a valid DOCX (no ``word/document.xml``) or its
        XML cannot be parsed.

    Notes
    -----
    Both top-level ``<m:oMath>`` elements and the ``<m:oMath>`` children of
    ``<m:oMathPara>`` (display equations) are returned. Nested ``<m:oMath>``
    elements inside another ``<m:oMath>`` (which Word does not actually
    produce) are skipped to avoid duplicate extraction.
    """
    path = Path(docx_path)
    if not path.exists():
        raise FileNotFoundError(f"DOCX file does not exist: {path}")

    try:
        with zipfile.ZipFile(path, "r") as archive:
            try:
                xml_bytes = archive.read("word/document.xml")
            except KeyError as e:
                raise ValueError(
                    f"{path} does not contain word/document.xml; "
                    "is it a valid DOCX file?"
                ) from e
    except zipfile.BadZipFile as e:
        raise ValueError(f"{path} is not a valid ZIP/DOCX archive") from e

    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as e:
        raise ValueError(f"Could not parse word/document.xml in {path}: {e}") from e

    results: List[Dict[str, Any]] = []
    for elem in _top_level_equations(root):
        try:
            latex = omml_to_latex(elem).strip()
        except Exception as e:  # pragma: no cover - defensive
            logger.warning(
                "Failed to convert OMML equation #%d to LaTeX: %s. "
                "Falling back to text content.",
                len(results),
                e,
            )
            latex = "".join(elem.itertext()).strip()

        results.append(
            {
                "index": len(results),
                "text": latex,
                "text_format": "latex",
                "raw_omml": ET.tostring(elem, encoding="unicode"),
            }
        )

    logger.debug("Extracted %d OMML equations from %s", len(results), path)
    return results


def _top_level_equations(root: ET.Element) -> Iterator[ET.Element]:
    """Yield the ``<m:oMath>`` elements of ``root`` in document order.

    The walk does not descend into an equation, so an ``m:oMath`` nested in
    another (which Word does not write) is not returned twice, and it skips
    tracked deletions: an equation inside ``w:del`` or ``w:moveFrom`` is no
    longer in the document. One pass over the tree, where checking every
    equation against every other grew with the square of their number.
    """
    stack = list(reversed(root))
    while stack:
        element = stack.pop()
        if element.tag in _REMOVED_REVISIONS:
            continue
        if element.tag in (_M + "oMath", _STRICT_M + "oMath"):
            yield element
            continue
        stack.extend(reversed(element))


def enrich_content_list_with_docx_equations(
    content_list: List[Dict[str, Any]],
    docx_path: Union[str, Path],
    *,
    page_idx_key: str = "page_idx",
    deduplicate_existing_equations: bool = True,
) -> List[Dict[str, Any]]:
    """Merge OMML equations extracted from ``docx_path`` into a parsed content list.

    The DOCX → PDF conversion that both the MinerU and Docling parsers rely on
    typically loses inline math. This helper extracts the original OMML
    equations directly from the DOCX file and inserts equation-typed blocks
    into ``content_list`` so they participate in downstream RAG indexing.

    Parameters
    ----------
    content_list:
        A list of MinerU-compatible content blocks as produced by
        :class:`raganything.parser.MineruParser` or
        :class:`raganything.parser.DoclingParser`. The list is *not* mutated;
        a new list is returned.
    docx_path:
        Path to the original ``.docx`` source.
    page_idx_key:
        Name of the page-index field on each block. Defaults to ``"page_idx"``,
        which matches both built-in parsers.
    deduplicate_existing_equations:
        When ``True`` (the default), equations already present in
        ``content_list`` (typically as ``"type": "equation"`` placeholders
        inserted by the parser) whose ``text`` matches an extracted OMML
        equation are kept and skipped. When ``False``, every extracted
        equation is appended even if a duplicate already exists.

    Returns
    -------
    list of dict
        A new content list with the extracted equations appended at the end
        (with ``page_idx`` copied from the last existing block, or 0 if the
        list is empty). Callers that need precise positional placement can
        re-sort or splice the returned list using ``raw_omml`` as a key.

    Notes
    -----
    Positioning equations within a PDF-derived content list is intrinsically
    lossy: the original DOCX paragraphs do not carry page numbers. For now
    the helper appends equations in document order at the tail of the list
    with a synthetic page index. This is sufficient for retrieval (the
    equations become indexable LaTeX text) but not for visual reconstruction.
    Callers needing positional accuracy can post-process the list using the
    ``raw_omml`` field returned by :func:`extract_omml_equations`.

    Limitations
    -----------
    - Deduplication compares the LaTeX ``text`` field exactly. It will
      therefore not match parser-emitted placeholder strings (e.g. ``"[FORMULA]"``)
      nor LaTeX produced by image-based equation OCR in MinerU/Docling, even
      when they semantically refer to the same equation. If a parser already
      emits LaTeX for some equations you may see both versions; pass
      ``deduplicate_existing_equations=False`` and post-process if you need
      a stricter merge policy.
    - All extracted equations are appended at the end of the returned list
      with ``page_idx`` copied from the last existing block (or ``0`` when
      the input is empty). Treat ``page_idx`` on enriched equations as a
      retrieval hint rather than a precise page-level location; use
      ``raw_omml`` to splice back into the correct position when ordering
      matters.
    """
    extracted = extract_omml_equations(docx_path)
    if not extracted:
        return list(content_list)

    existing_equations: set = set()
    if deduplicate_existing_equations:
        for block in content_list:
            if block.get("type") == "equation":
                text = (block.get("text") or "").strip()
                if text:
                    existing_equations.add(text)

    last_page_idx = 0
    if content_list:
        try:
            last_page_idx = int(content_list[-1].get(page_idx_key, 0) or 0)
        except (TypeError, ValueError):
            last_page_idx = 0

    enriched: List[Dict[str, Any]] = list(content_list)
    appended = 0
    for eq in extracted:
        latex = eq["text"].strip()
        if not latex:
            continue
        if deduplicate_existing_equations and latex in existing_equations:
            continue
        enriched.append(
            {
                "type": "equation",
                "img_path": "",
                "text": latex,
                "text_format": "latex",
                page_idx_key: last_page_idx,
                "_source": "omml_extractor",
            }
        )
        appended += 1

    logger.info(
        "Enriched content list with %d/%d OMML equations from %s",
        appended,
        len(extracted),
        docx_path,
    )
    return enriched


# --- OMML → LaTeX recursive transformer ----------------------------------


def omml_to_latex(element: ET.Element) -> str:
    """Convert a single ``<m:oMath>`` element (or any of its children) to LaTeX.

    The function is a small recursive descent transformer. For each known OMML
    construct it emits the canonical LaTeX form; unknown elements fall through
    to their concatenated text content so that callers always get *some*
    searchable representation.

    Parameters
    ----------
    element:
        An :class:`xml.etree.ElementTree.Element` from the OMML namespace.
        Typically the root ``<m:oMath>`` returned by
        :func:`extract_omml_equations`, but any descendant works too.

    Returns
    -------
    str
        A LaTeX string. The result is *not* wrapped in math delimiters
        (``$ ... $`` or ``\\[ ... \\]``); the caller chooses the context.
    """
    return _convert(element)


def _convert(element: Optional[ET.Element]) -> str:
    if element is None:
        return ""

    tag = _local_name(element.tag)
    handler = _HANDLERS.get(tag)
    if handler is not None:
        return handler(element)

    # Generic fallback: concatenate child conversions, then own text.
    parts = [_text_for(element)]
    for child in element:
        parts.append(_convert(child))
        if child.tail:
            parts.append(_escape_text(child.tail))
    return "".join(p for p in parts if p)


def _local_name(qname: str) -> str:
    if "}" in qname:
        return qname.split("}", 1)[1]
    return qname


def _text_for(element: ET.Element) -> str:
    if element.text is None:
        return ""
    return _escape_text(element.text)


def _escape_text(text: str) -> str:
    """Map common Word math symbols to LaTeX commands; pass through the rest."""
    if not text:
        return ""
    out = []
    for index, ch in enumerate(text):
        replacement = _SYMBOL_TO_LATEX.get(ch)
        out.append(replacement if replacement is not None else ch)
        if (
            replacement is not None
            and replacement[-1].isalpha()
            and (
                index + 1 == len(text)
                or re.match(r"[A-Za-z]", text[index + 1 : index + 2])
            )
        ):
            # A control word consumes following ASCII letters: without the
            # separator, a≤b becomes the unrelated command "\\leqb". At a text
            # node's end, the next node may begin with a variable too. Terminate
            # only generated commands so literal LaTeX split over runs is kept.
            out.append(" ")
    return "".join(out)


def _children_by_tag(element: ET.Element, tag: str) -> List[ET.Element]:
    names = (_M + tag, _STRICT_M + tag)
    return [c for c in element if c.tag in names]


def _math_val(element: ET.Element, default: str = "") -> str:
    """Read m:val in the math element's own OOXML namespace."""
    ns = _STRICT_M if element.tag.startswith(_STRICT_M) else _M
    return element.get(ns + "val", default)


def _first_child(element: ET.Element, tag: str) -> Optional[ET.Element]:
    children = _children_by_tag(element, tag)
    return children[0] if children else None


def _convert_children(element: Optional[ET.Element]) -> str:
    # Tolerate a missing child element: handlers like _h_fraction or
    # _h_radical pass the result of _first_child() directly here, which can
    # be None when the source DOCX is malformed (a fraction without m:num,
    # a radical without m:e, ...). Returning "" keeps the converter on its
    # recall-over-correctness contract instead of raising.
    if element is None:
        return ""
    parts = []
    for child in element:
        parts.append(_convert(child))
        if child.tail:
            parts.append(_escape_text(child.tail))
    return "".join(parts)


# --- Per-element handlers -------------------------------------------------
#
# Each handler is responsible for producing the LaTeX equivalent of one OMML
# construct and for recursing into its semantically meaningful children.


def _h_omath(element: ET.Element) -> str:
    return _convert_children(element)


def _h_omath_para(element: ET.Element) -> str:
    # Display math container; we just join inner equations with a space.
    return " ".join(_convert(c) for c in _children_by_tag(element, "oMath"))


def _h_run(element: ET.Element) -> str:
    word_ns = _STRICT_W if element.tag.startswith((_STRICT_M, _STRICT_W)) else _W
    vanish = element.find(f"{word_ns}rPr/{word_ns}vanish")
    if vanish is not None:
        val = (vanish.get(word_ns + "val") or "on").strip().lower()
        if val not in ("0", "off", "false"):
            return ""
    # m:r can mix m:t and w:t, and field results can use w:r. Read only
    # direct text nodes in order, skipping w:instrText and w:delText.
    return "".join(
        _text_for(c)
        for c in element
        if c.tag in (_M + "t", _W + "t", _STRICT_M + "t", _STRICT_W + "t")
    )


def _h_text(element: ET.Element) -> str:
    return _text_for(element)


def _h_fraction(element: ET.Element) -> str:
    num = _first_child(element, "num")
    den = _first_child(element, "den")
    # m:fPr/m:type noBar stacks the two parts with no line between them:
    # Word's binomial coefficient is one inside parentheses.
    cmd = r"\frac"
    pr = _first_child(element, "fPr")
    type_elem = _first_child(pr, "type") if pr is not None else None
    if type_elem is not None and _math_val(type_elem) == "noBar":
        cmd = r"\genfrac{}{}{0pt}{}"
    return cmd + "{" + _convert_children(num) + "}{" + _convert_children(den) + "}"


def _h_superscript(element: ET.Element) -> str:
    base = _first_child(element, "e")
    sup = _first_child(element, "sup")
    return "{" + _convert_children(base) + "}^{" + _convert_children(sup) + "}"


def _h_subscript(element: ET.Element) -> str:
    base = _first_child(element, "e")
    sub = _first_child(element, "sub")
    return "{" + _convert_children(base) + "}_{" + _convert_children(sub) + "}"


def _h_sub_superscript(element: ET.Element) -> str:
    base = _first_child(element, "e")
    sub = _first_child(element, "sub")
    sup = _first_child(element, "sup")
    return (
        "{"
        + _convert_children(base)
        + "}_{"
        + _convert_children(sub)
        + "}^{"
        + _convert_children(sup)
        + "}"
    )


def _h_pre_sub_superscript(element: ET.Element) -> str:
    # m:sPre — a pre-script: prescripts to the left of the base.
    base = _first_child(element, "e")
    sub = _first_child(element, "sub")
    sup = _first_child(element, "sup")
    return (
        "{}_{"
        + _convert_children(sub)
        + "}^{"
        + _convert_children(sup)
        + "}{"
        + _convert_children(base)
        + "}"
    )


def _is_hidden(properties: Optional[ET.Element], tag: str) -> bool:
    # Hidden degrees and limits can retain text. A flag without m:val means on.
    flag = _first_child(properties, tag) if properties is not None else None
    return flag is not None and _math_val(flag, "1").lower() in {"1", "true", "on"}


def _h_radical(element: ET.Element) -> str:
    deg = _first_child(element, "deg")
    rad_pr = _first_child(element, "radPr")
    base = _first_child(element, "e")
    base_latex = _convert_children(base)
    if deg is not None and list(deg) and not _is_hidden(rad_pr, "degHide"):
        return r"\sqrt[" + _convert_children(deg) + "]{" + base_latex + "}"
    return r"\sqrt{" + base_latex + "}"


def _h_nary(element: ET.Element) -> str:
    # m:nary — n-ary operator (sum, integral, etc.). The operator character
    # lives in m:naryPr/m:chr/@m:val; defaults to the integral sign per ECMA-376.
    pr = _first_child(element, "naryPr")
    # ECMA-376 §22.1.2.74: when m:chr is absent the operator defaults to
    # the integral sign. When m:chr is present but its value is not in our
    # LaTeX table, fall back to the original Unicode character rather than
    # silently rewriting it to \int — preserving the symbol keeps the
    # equation searchable for downstream RAG even when the operator is
    # exotic (e.g. \bigsqcup, \bigwedge, custom math fonts).
    op = r"\int"
    if pr is not None:
        chr_elem = _first_child(pr, "chr")
        if chr_elem is not None:
            val = _math_val(chr_elem)
            if val:
                op = _NARY_OPERATORS.get(val, val)
    sub = _first_child(element, "sub")
    sup = _first_child(element, "sup")
    base = _first_child(element, "e")
    out = op
    if sub is not None and list(sub) and not _is_hidden(pr, "subHide"):
        out += "_{" + _convert_children(sub) + "}"
    if sup is not None and list(sup) and not _is_hidden(pr, "supHide"):
        out += "^{" + _convert_children(sup) + "}"
    if base is not None:
        body = _convert_children(base)
        if body:
            out += " " + body
    return out


def _h_function(element: ET.Element) -> str:
    # m:func — applied function such as sin, cos, log, ln. fName provides
    # the function name (typically a m:r run); m:e provides the argument.
    fname = _first_child(element, "fName")
    arg = _first_child(element, "e")
    arg_latex = _convert_children(arg) if arg is not None else ""
    # Word writes lim, max, min and the like with their limit around the name:
    # fName holds m:limLow (or m:limUpp) whose base is the name.
    for limit_tag, script in (("limLow", "_"), ("limUpp", "^")):
        limit = _first_child(fname, limit_tag) if fname is not None else None
        if limit is None:
            continue
        base = _convert_children(_first_child(limit, "e")).strip()
        if base in _FUNCTION_NAMES:
            bound = _convert_children(_first_child(limit, "lim"))
            return f"\\{base}{script}{{{bound}}}{{{arg_latex}}}"
    name = _convert_children(fname).strip() if fname is not None else ""
    # If the name matches a known LaTeX command, keep it as a control sequence.
    if name in _FUNCTION_NAMES:
        return f"\\{name}{{{arg_latex}}}"
    # Word puts the brackets of f(x) in the argument, as a delimiter object;
    # adding another pair around it read f((x)).
    if arg is not None and len(arg) == 1 and arg[0].tag in (_M + "d", _STRICT_M + "d"):
        return f"{name}{arg_latex}"
    return f"{name}({arg_latex})"


# Function names that are LaTeX commands: the trigonometric and logarithmic
# ones and the other names Word recognises as functions in an equation.
_FUNCTION_NAMES = frozenset(
    {
        "sin",
        "cos",
        "tan",
        "csc",
        "sec",
        "cot",
        "sinh",
        "cosh",
        "tanh",
        "coth",
        "arcsin",
        "arccos",
        "arctan",
        "log",
        "lg",
        "ln",
        "exp",
        "lim",
        "liminf",
        "limsup",
        "max",
        "min",
        "sup",
        "inf",
        "det",
        "dim",
        "ker",
        "arg",
        "deg",
        "gcd",
        "hom",
        "Pr",
    }
)


def _h_delimiter(element: ET.Element) -> str:
    # m:d — delimited expression. m:dPr/@begChr and @endChr give the actual
    # opening/closing characters; defaults are parentheses. m:sepChr
    # separates several m:e and defaults to a vertical bar, as in P(A|B)
    # (ECMA-376 sepChr).
    pr = _first_child(element, "dPr")
    beg, end, sep = "(", ")", "|"
    if pr is not None:
        beg_elem = _first_child(pr, "begChr")
        end_elem = _first_child(pr, "endChr")
        sep_elem = _first_child(pr, "sepChr")
        if beg_elem is not None:
            beg = _math_val(beg_elem, beg)
        if end_elem is not None:
            end = _math_val(end_elem, end)
        if sep_elem is not None:
            sep = _math_val(sep_elem, sep)
    inner = sep.join(_convert_children(e) for e in _children_by_tag(element, "e"))
    opening = _delim_to_latex(beg)
    closing = _delim_to_latex(end)
    # \langle, \lfloor, \lceil and their closing forms are control words, which
    # consume the ASCII letters after them: ⟨x⟩ would read "\langlex". Separate
    # them as _escape_text does for symbols; whatever follows the closing one
    # is in another node, so it is always separated.
    if (
        opening[:1] == "\\"
        and opening[-1:].isalpha()
        and re.match(r"[A-Za-z]", inner[:1])
    ):
        opening += " "
    if closing[:1] == "\\" and closing[-1:].isalpha():
        closing += " "
    return opening + inner + closing


def _delim_to_latex(ch: str) -> str:
    mapping = {
        "(": "(",
        ")": ")",
        "[": "[",
        "]": "]",
        "{": r"\{",
        "}": r"\}",
        "|": "|",
        "\u2016": r"\|",  # DOUBLE VERTICAL LINE
        "\u27e8": r"\langle",
        "\u27e9": r"\rangle",
        "\u230a": r"\lfloor",
        "\u230b": r"\rfloor",
        "\u2308": r"\lceil",
        "\u2309": r"\rceil",
        # An empty begChr/endChr means no delimiter on that side, as on the
        # closing side of a cases brace. "." is a null delimiter only after
        # \left or \right, which this converter does not emit.
        "": "",
    }
    return mapping.get(ch, ch)


def _h_matrix(element: ET.Element) -> str:
    rows = _children_by_tag(element, "mr")
    body = []
    for row in rows:
        cells = [_convert_children(e) for e in _children_by_tag(row, "e")]
        body.append(" & ".join(cells))
    return r"\begin{matrix} " + r" \\ ".join(body) + r" \end{matrix}"


def _h_eq_array(element: ET.Element) -> str:
    # m:eqArr — equation array: one m:e per row, stacked vertically. Without
    # a row break, a system of equations reads as one equation. aligned also
    # keeps an "&" in a row valid; outside an alignment environment it is a
    # LaTeX error.
    rows = [_convert_children(e) for e in _children_by_tag(element, "e")]
    return r"\begin{aligned} " + r" \\ ".join(rows) + r" \end{aligned}"


def _h_bar(element: ET.Element) -> str:
    # m:bar — accent bar; pos="top" → overline, pos="bot" → underline.
    # Without m:pos, Office draws the bar at the bottom ([MS-OE376], note on
    # ECMA-376 Part 4 7.1.2.84 pos; the standard itself says top).
    pr = _first_child(element, "barPr")
    pos = "bot"
    if pr is not None:
        pos_elem = _first_child(pr, "pos")
        if pos_elem is not None:
            pos = _math_val(pos_elem, pos)
    base = _first_child(element, "e")
    inner = _convert_children(base)
    return (r"\overline{" if pos == "top" else r"\underline{") + inner + "}"


def _h_acc(element: ET.Element) -> str:
    # m:acc — accent (hat, tilde, dot, etc.). m:accPr/m:chr gives the char.
    pr = _first_child(element, "accPr")
    chr_val = "\u0302"  # combining circumflex (hat) by default
    if pr is not None:
        chr_elem = _first_child(pr, "chr")
        if chr_elem is not None:
            chr_val = _math_val(chr_elem, chr_val)
    inner = _convert_children(_first_child(element, "e"))
    if not chr_val:
        return inner
    if chr_val == "\u033f":  # COMBINING DOUBLE OVERLINE
        return r"\overline{\overline{" + inner + "}}"
    accent = {
        "\u0300": r"\grave",
        "\u0301": r"\acute",
        "\u0302": r"\hat",
        "\u0303": r"\tilde",
        "\u0304": r"\bar",
        "\u0305": r"\overline",  # Word's "Bar" accent
        "\u0306": r"\breve",
        "\u0307": r"\dot",
        "\u0308": r"\ddot",
        "\u030a": r"\mathring",
        "\u030c": r"\check",
        "\u20d6": r"\overleftarrow",
        "\u20d7": r"\vec",
        "\u20db": r"\dddot",
        "\u20dc": r"\ddddot",
        "\u20e1": r"\overleftrightarrow",
    }.get(chr_val)
    if accent is None:
        # Keep the character: another accent would change the meaning.
        return r"\overset{" + chr_val + "}{" + inner + "}"
    return accent + "{" + inner + "}"


def _h_group_chr(element: ET.Element) -> str:
    # m:groupChr — group expression with a character on top or bottom (e.g.
    # an over-brace). We emit the most common forms and fall through.
    pr = _first_child(element, "groupChrPr")
    # ECMA-376 groupChrPr: when m:chr is omitted the character is U+23DF
    # (BOTTOM CURLY BRACKET), placed at the bottom.
    chr_val = "\u23df"
    pos = "top"
    if pr is not None:
        chr_elem = _first_child(pr, "chr")
        pos_elem = _first_child(pr, "pos")
        if chr_elem is not None:
            chr_val = _math_val(chr_elem, chr_val)
        if pos_elem is not None:
            pos = _math_val(pos_elem, pos)
    base = _first_child(element, "e")
    inner = _convert_children(base)
    if chr_val == "\u23de":  # TOP CURLY BRACKET
        return r"\overbrace{" + inner + "}"
    if chr_val == "\u23df":  # BOTTOM CURLY BRACKET
        return r"\underbrace{" + inner + "}"
    if pos == "bot":
        return r"\underset{" + chr_val + "}{" + inner + "}"
    return r"\overset{" + chr_val + "}{" + inner + "}"


def _h_lim_low(element: ET.Element) -> str:
    base = _first_child(element, "e")
    lim = _first_child(element, "lim")
    return _convert_children(base) + "_{" + _convert_children(lim) + "}"


def _h_lim_upp(element: ET.Element) -> str:
    base = _first_child(element, "e")
    lim = _first_child(element, "lim")
    return _convert_children(base) + "^{" + _convert_children(lim) + "}"


def _h_box(element: ET.Element) -> str:
    return _convert_children(_first_child(element, "e"))


def _h_border_box(element: ET.Element) -> str:
    # m:borderBox draws a box around its base. Word's "cancel" is a border
    # box with all four sides hidden and a diagonal strike, so the sides and
    # strikes in m:borderBoxPr decide the command.
    body = _convert_children(_first_child(element, "e"))
    pr = _first_child(element, "borderBoxPr")

    def on(prop: str) -> bool:
        child = _first_child(pr, prop) if pr is not None else None
        if child is None:
            return False
        val = (_math_val(child) or "on").strip().lower()
        return val not in ("0", "off", "false")

    hidden = all(on(side) for side in ("hideTop", "hideBot", "hideLeft", "hideRight"))
    text = body if hidden else r"\boxed{" + body + "}"
    up, down = on("strikeBLTR"), on("strikeTLBR")
    if up and down:
        return r"\xcancel{" + text + "}"
    if up:
        return r"\cancel{" + text + "}"
    if down:
        return r"\bcancel{" + text + "}"
    return text


def _h_phantom(element: ET.Element) -> str:
    # A phantom shows its base unless m:phantPr/m:show is off: Word writes
    # one with the base shown for \smash-like spacing, and only show off is
    # \phantom (the space kept, the base hidden).
    body = _convert_children(_first_child(element, "e"))
    pr = _first_child(element, "phantPr")
    show = _first_child(pr, "show") if pr is not None else None
    if show is not None:
        val = (_math_val(show) or "on").strip().lower()
        if val in ("0", "off", "false"):
            return r"\phantom{" + body + "}"
    return body


def _h_removed(element: ET.Element) -> str:
    # w:del / w:moveFrom inside an equation: math deleted, or moved away, with
    # track changes on.
    return ""


def _h_pass_through(element: ET.Element) -> str:
    """Default for elements whose semantics are 'recurse on children'."""
    return _convert_children(element)


# Map of OMML local-name → handler. Anything not listed falls through to the
# generic recursive descent in :func:`_convert`, which preserves text content.
_HANDLERS: Dict[str, Any] = {
    "oMath": _h_omath,
    "oMathPara": _h_omath_para,
    "r": _h_run,
    "t": _h_text,
    "f": _h_fraction,
    "sSup": _h_superscript,
    "sSub": _h_subscript,
    "sSubSup": _h_sub_superscript,
    "sPre": _h_pre_sub_superscript,
    "rad": _h_radical,
    "nary": _h_nary,
    "func": _h_function,
    "d": _h_delimiter,
    "m": _h_matrix,
    "eqArr": _h_eq_array,
    "bar": _h_bar,
    "acc": _h_acc,
    "groupChr": _h_group_chr,
    "limLow": _h_lim_low,
    "limUpp": _h_lim_upp,
    "box": _h_box,
    "borderBox": _h_border_box,
    "phant": _h_phantom,
    "del": _h_removed,
    "moveFrom": _h_removed,
    # Pass-through containers that have no LaTeX equivalent of their own.
    "e": _h_pass_through,
    "num": _h_pass_through,
    "den": _h_pass_through,
    "sub": _h_pass_through,
    "sup": _h_pass_through,
    "deg": _h_pass_through,
    "fName": _h_pass_through,
    "lim": _h_pass_through,
    "mr": _h_pass_through,
}


__all__ = [
    "extract_omml_equations",
    "enrich_content_list_with_docx_equations",
    "omml_to_latex",
]
