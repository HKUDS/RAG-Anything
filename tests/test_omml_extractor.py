"""Tests for raganything.omml_extractor.

These tests build minimal in-memory DOCX archives and OMML XML fragments so
the converter can be exercised end-to-end without requiring a real Word
document on disk.
"""

from __future__ import annotations

import io
import zipfile
from xml.etree import ElementTree as ET

import pytest

from raganything.omml_extractor import (
    enrich_content_list_with_docx_equations,
    extract_omml_equations,
    omml_to_latex,
)

NS_DECL = (
    'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math" '
    'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
)


def _wrap_in_omath(inner: str) -> ET.Element:
    """Parse `<m:oMath>{inner}</m:oMath>` into an Element with namespaces."""
    xml = f"<m:oMath {NS_DECL}>{inner}</m:oMath>"
    return ET.fromstring(xml)


def _make_docx(equations_xml: str, *, ns_decl: str = NS_DECL) -> bytes:
    """Build a minimal in-memory DOCX archive containing the given equations.

    `equations_xml` should be a sequence of <m:oMath> elements (already
    namespaced with the m: prefix). They are inserted inside a single
    <w:p>/<w:r> paragraph so the resulting XML is well-formed.
    """
    document_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f"<w:document {ns_decl}>"
        "<w:body>"
        "<w:p>"
        f"{equations_xml}"
        "</w:p>"
        "</w:body>"
        "</w:document>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", document_xml)
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>',
        )
    buf.seek(0)
    return buf.getvalue()


class TestOmmlToLatex:
    """Direct conversion of OMML XML fragments to LaTeX."""

    def test_simple_run(self):
        elem = _wrap_in_omath("<m:r><m:t>x</m:t></m:r>")
        assert omml_to_latex(elem) == "x"

    def test_math_run_preserves_word_text_in_order(self):
        elem = _wrap_in_omath("<m:r><m:t>x</m:t><w:t>≤</w:t><m:t>y</m:t></m:r>")
        assert omml_to_latex(elem) == r"x\leq y"

    def test_word_runs_keep_only_visible_text(self):
        elem = _wrap_in_omath(
            '<w:del w:id="1" w:author="A"><w:r><w:delText>old</w:delText></w:r></w:del>'
            '<w:ins w:id="2" w:author="A">'
            "<w:r><w:rPr><w:vanish/></w:rPr><w:t>hidden</w:t></w:r>"
            '<w:r><w:rPr><w:vanish w:val="0"/></w:rPr><w:t>new</w:t></w:r>'
            "</w:ins>"
        )
        assert omml_to_latex(elem) == "new"

    def test_fraction(self):
        elem = _wrap_in_omath(
            "<m:f>"
            "<m:num><m:r><m:t>a</m:t></m:r></m:num>"
            "<m:den><m:r><m:t>b</m:t></m:r></m:den>"
            "</m:f>"
        )
        assert omml_to_latex(elem) == r"\frac{a}{b}"

    @pytest.mark.parametrize(
        ("fraction_type", "expected"),
        [
            ("bar", r"\frac{n}{k}"),
            ("noBar", r"\genfrac{}{}{0pt}{}{n}{k}"),
        ],
    )
    def test_fraction_type(self, fraction_type, expected):
        # Word's binomial coefficient is a no-bar fraction: as \frac it read
        # as n/k.
        elem = _wrap_in_omath(
            "<m:f>"
            f'<m:fPr><m:type m:val="{fraction_type}"/></m:fPr>'
            "<m:num><m:r><m:t>n</m:t></m:r></m:num>"
            "<m:den><m:r><m:t>k</m:t></m:r></m:den>"
            "</m:f>"
        )
        assert omml_to_latex(elem) == expected

    @pytest.mark.parametrize(
        ("phant_pr", "expected"),
        [
            ("", "x"),
            ("<m:phantPr/>", "x"),
            ("<m:phantPr><m:show/></m:phantPr>", "x"),
            ('<m:phantPr><m:show m:val="1"/></m:phantPr>', "x"),
            ('<m:phantPr><m:show m:val="0"/></m:phantPr>', r"\phantom{x}"),
            ('<m:phantPr><m:show m:val="off"/></m:phantPr>', r"\phantom{x}"),
        ],
    )
    def test_phantom_shows_its_base_unless_hidden(self, phant_pr, expected):
        elem = _wrap_in_omath(
            f"<m:phant>{phant_pr}<m:e><m:r><m:t>x</m:t></m:r></m:e></m:phant>"
        )
        assert omml_to_latex(elem) == expected

    def test_superscript(self):
        elem = _wrap_in_omath(
            "<m:sSup>"
            "<m:e><m:r><m:t>x</m:t></m:r></m:e>"
            "<m:sup><m:r><m:t>2</m:t></m:r></m:sup>"
            "</m:sSup>"
        )
        assert omml_to_latex(elem) == "{x}^{2}"

    def test_subscript(self):
        elem = _wrap_in_omath(
            "<m:sSub>"
            "<m:e><m:r><m:t>x</m:t></m:r></m:e>"
            "<m:sub><m:r><m:t>i</m:t></m:r></m:sub>"
            "</m:sSub>"
        )
        assert omml_to_latex(elem) == "{x}_{i}"

    def test_sub_superscript(self):
        elem = _wrap_in_omath(
            "<m:sSubSup>"
            "<m:e><m:r><m:t>x</m:t></m:r></m:e>"
            "<m:sub><m:r><m:t>i</m:t></m:r></m:sub>"
            "<m:sup><m:r><m:t>2</m:t></m:r></m:sup>"
            "</m:sSubSup>"
        )
        assert omml_to_latex(elem) == "{x}_{i}^{2}"

    def test_radical_simple(self):
        elem = _wrap_in_omath(
            "<m:rad><m:deg></m:deg><m:e><m:r><m:t>x</m:t></m:r></m:e></m:rad>"
        )
        assert omml_to_latex(elem) == r"\sqrt{x}"

    def test_radical_with_degree(self):
        elem = _wrap_in_omath(
            "<m:rad>"
            "<m:deg><m:r><m:t>3</m:t></m:r></m:deg>"
            "<m:e><m:r><m:t>x</m:t></m:r></m:e>"
            "</m:rad>"
        )
        assert omml_to_latex(elem) == r"\sqrt[3]{x}"

    @pytest.mark.parametrize(
        ("hidden", "expected"),
        [
            ("1", r"\sqrt{x}"),
            ("true", r"\sqrt{x}"),
            ("0", r"\sqrt[3]{x}"),
            ("false", r"\sqrt[3]{x}"),
        ],
    )
    def test_radical_respects_hidden_degree_property(self, hidden, expected):
        elem = _wrap_in_omath(
            "<m:rad>"
            f'<m:radPr><m:degHide m:val="{hidden}"/></m:radPr>'
            "<m:deg><m:r><m:t>3</m:t></m:r></m:deg>"
            "<m:e><m:r><m:t>x</m:t></m:r></m:e>"
            "</m:rad>"
        )

        assert omml_to_latex(elem) == expected

    @pytest.mark.parametrize(
        ("properties", "operator"),
        [
            ("", r"\sum_{i=1}^{n}"),
            ('<m:subHide m:val="on"/>', r"\sum^{n}"),
            ('<m:supHide m:val="1"/>', r"\sum_{i=1}"),
            ('<m:subHide m:val="true"/><m:supHide/>', r"\sum"),
            ('<m:subHide m:val="0"/><m:supHide m:val="off"/>', r"\sum_{i=1}^{n}"),
        ],
    )
    def test_summation_with_bounds(self, properties, operator):
        # Hidden limits can still contain text. The scripts on x remain visible.
        elem = _wrap_in_omath(
            "<m:nary>"
            f'<m:naryPr><m:chr m:val="\u2211"/>{properties}</m:naryPr>'
            "<m:sub><m:r><m:t>i=1</m:t></m:r></m:sub>"
            "<m:sup><m:r><m:t>n</m:t></m:r></m:sup>"
            "<m:e>"
            "<m:sSubSup>"
            "<m:e><m:r><m:t>x</m:t></m:r></m:e>"
            "<m:sub><m:r><m:t>i</m:t></m:r></m:sub>"
            "<m:sup><m:r><m:t>2</m:t></m:r></m:sup>"
            "</m:sSubSup>"
            "</m:e>"
            "</m:nary>"
        )
        assert omml_to_latex(elem) == operator + r" {x}_{i}^{2}"

    def test_integral_default_operator(self):
        # No m:chr → defaults to integral sign.
        elem = _wrap_in_omath(
            "<m:nary>"
            "<m:sub><m:r><m:t>0</m:t></m:r></m:sub>"
            "<m:sup><m:r><m:t>1</m:t></m:r></m:sup>"
            "<m:e><m:r><m:t>f</m:t></m:r></m:e>"
            "</m:nary>"
        )
        assert omml_to_latex(elem) == r"\int_{0}^{1} f"

    def test_known_function(self):
        elem = _wrap_in_omath(
            "<m:func>"
            "<m:fName><m:r><m:t>sin</m:t></m:r></m:fName>"
            "<m:e><m:r><m:t>x</m:t></m:r></m:e>"
            "</m:func>"
        )
        assert omml_to_latex(elem) == r"\sin{x}"

    def test_unknown_function_uses_parens(self):
        elem = _wrap_in_omath(
            "<m:func>"
            "<m:fName><m:r><m:t>foo</m:t></m:r></m:fName>"
            "<m:e><m:r><m:t>x</m:t></m:r></m:e>"
            "</m:func>"
        )
        assert omml_to_latex(elem) == "foo(x)"

    def test_limit_under_a_function_name(self):
        # Word writes lim with its limit as m:limLow inside fName
        elem = _wrap_in_omath(
            "<m:func>"
            "<m:fName><m:limLow>"
            "<m:e><m:r><m:t>lim</m:t></m:r></m:e>"
            "<m:lim><m:r><m:t>x\u21920</m:t></m:r></m:lim>"
            "</m:limLow></m:fName>"
            "<m:e><m:r><m:t>f</m:t></m:r></m:e>"
            "</m:func>"
        )
        assert omml_to_latex(elem) == r"\lim_{x\to0}{f}"

    def test_word_function_name_keeps_its_argument_brackets(self):
        elem = _wrap_in_omath(
            "<m:func>"
            "<m:fName><m:r><m:t>gcd</m:t></m:r></m:fName>"
            "<m:e><m:d><m:e><m:r><m:t>a,b</m:t></m:r></m:e></m:d></m:e>"
            "</m:func>"
        )
        assert omml_to_latex(elem) == r"\gcd{(a,b)}"

    def test_unknown_function_does_not_double_its_argument_brackets(self):
        elem = _wrap_in_omath(
            "<m:func>"
            "<m:fName><m:r><m:t>sgn</m:t></m:r></m:fName>"
            "<m:e><m:d><m:e><m:r><m:t>x</m:t></m:r></m:e></m:d></m:e>"
            "</m:func>"
        )
        assert omml_to_latex(elem) == "sgn(x)"

    def test_delimiter_default_parentheses(self):
        elem = _wrap_in_omath("<m:d><m:e><m:r><m:t>x+y</m:t></m:r></m:e></m:d>")
        assert omml_to_latex(elem) == "(x+y)"

    def test_delimiter_brackets(self):
        elem = _wrap_in_omath(
            "<m:d>"
            '<m:dPr><m:begChr m:val="["/><m:endChr m:val="]"/></m:dPr>'
            "<m:e><m:r><m:t>x</m:t></m:r></m:e>"
            "</m:d>"
        )
        assert omml_to_latex(elem) == "[x]"

    @pytest.mark.parametrize(
        "delimiter_pr,expected",
        [
            # ECMA-376: without m:sepChr the separator is a vertical bar.
            ("", "P(A|B)"),
            ("<m:dPr><m:ctrlPr/></m:dPr>", "P(A|B)"),
            ('<m:dPr><m:sepChr m:val="|"/></m:dPr>', "P(A|B)"),
            ('<m:dPr><m:sepChr m:val=","/></m:dPr>', "P(A,B)"),
            ('<m:dPr><m:sepChr m:val=""/></m:dPr>', "P(AB)"),
        ],
    )
    def test_delimiter_separator(self, delimiter_pr, expected):
        elem = _wrap_in_omath(
            "<m:r><m:t>P</m:t></m:r>"
            f"<m:d>{delimiter_pr}"
            "<m:e><m:r><m:t>A</m:t></m:r></m:e>"
            "<m:e><m:r><m:t>B</m:t></m:r></m:e>"
            "</m:d>"
        )
        assert omml_to_latex(elem) == expected

    @pytest.mark.parametrize(
        "beg,end,expected",
        [
            ("\u27e8", "\u27e9", r"\langle x\rangle"),
            ("\u230a", "\u230b", r"\lfloor x\rfloor"),
            ("\u2308", "\u2309", r"\lceil x\rceil"),
        ],
    )
    def test_command_delimiters_are_separated_from_variables(self, beg, end, expected):
        # \langle, \lfloor and \lceil are control words: a letter right after
        # one extends its name, so "\langlex" is an undefined command.
        elem = _wrap_in_omath(
            "<m:d>"
            f'<m:dPr><m:begChr m:val="{beg}"/><m:endChr m:val="{end}"/></m:dPr>'
            "<m:e><m:r><m:t>x</m:t></m:r></m:e>"
            "</m:d>"
        )
        assert omml_to_latex(elem).rstrip() == expected

    def test_closing_command_delimiter_is_separated_from_the_next_run(self):
        elem = _wrap_in_omath(
            "<m:d>"
            '<m:dPr><m:begChr m:val="\u27e8"/><m:sepChr m:val=","/>'
            '<m:endChr m:val="\u27e9"/></m:dPr>'
            "<m:e><m:r><m:t>a</m:t></m:r></m:e>"
            "<m:e><m:r><m:t>b</m:t></m:r></m:e>"
            "</m:d>"
            "<m:r><m:t>c</m:t></m:r>"
        )
        assert omml_to_latex(elem) == r"\langle a,b\rangle c"

    @pytest.mark.parametrize("revision", ["del", "moveFrom"])
    def test_tracked_deletion_inside_an_equation_is_left_out(self, revision):
        # x + y edited to x + z with track changes on
        elem = _wrap_in_omath(
            "<m:r><m:t>x+</m:t></m:r>"
            f'<w:{revision} w:id="1" w:author="A"><m:r><m:t>y</m:t></m:r></w:{revision}>'
            '<w:ins w:id="2" w:author="A"><m:r><m:t>z</m:t></m:r></w:ins>'
        )
        assert omml_to_latex(elem) == "x+z"

    def test_matrix_2x2(self):
        elem = _wrap_in_omath(
            "<m:m>"
            "<m:mr>"
            "<m:e><m:r><m:t>a</m:t></m:r></m:e>"
            "<m:e><m:r><m:t>b</m:t></m:r></m:e>"
            "</m:mr>"
            "<m:mr>"
            "<m:e><m:r><m:t>c</m:t></m:r></m:e>"
            "<m:e><m:r><m:t>d</m:t></m:r></m:e>"
            "</m:mr>"
            "</m:m>"
        )
        assert omml_to_latex(elem) == r"\begin{matrix} a & b \\ c & d \end{matrix}"

    def test_equation_array_keeps_rows_apart(self):
        elem = _wrap_in_omath(
            "<m:eqArr>"
            "<m:e><m:r><m:t>x+y=1</m:t></m:r></m:e>"
            "<m:e><m:r><m:t>x-y=3</m:t></m:r></m:e>"
            "</m:eqArr>"
        )
        assert omml_to_latex(elem) == r"\begin{aligned} x+y=1 \\ x-y=3 \end{aligned}"

    def test_cases_brace_has_no_closing_delimiter(self):
        elem = _wrap_in_omath(
            "<m:d>"
            '<m:dPr><m:begChr m:val="{"/><m:endChr m:val=""/></m:dPr>'
            "<m:e><m:eqArr>"
            "<m:e><m:r><m:t>x,&amp;x&gt;0</m:t></m:r></m:e>"
            "<m:e><m:r><m:t>-x,&amp;x&lt;0</m:t></m:r></m:e>"
            "</m:eqArr></m:e>"
            "</m:d>"
        )
        assert (
            omml_to_latex(elem) == r"\{\begin{aligned} x,&x>0 \\ -x,&x<0 \end{aligned}"
        )

    def test_empty_opening_delimiter_is_omitted(self):
        elem = _wrap_in_omath(
            "<m:d>"
            '<m:dPr><m:begChr m:val=""/><m:endChr m:val="|"/></m:dPr>'
            "<m:e><m:r><m:t>F(x)</m:t></m:r></m:e>"
            "</m:d>"
        )
        assert omml_to_latex(elem) == "F(x)|"

    @pytest.mark.parametrize(
        "char,expected",
        [
            ("\u0302", r"\hat{x}"),
            ("\u0304", r"\bar{x}"),
            ("\u0305", r"\overline{x}"),  # Word's "Bar", as in a sample mean
            ("\u033f", r"\overline{\overline{x}}"),
            ("\u0300", r"\grave{x}"),
            ("\u0301", r"\acute{x}"),
            ("\u030a", r"\mathring{x}"),
            ("\u20db", r"\dddot{x}"),
            ("\u20dc", r"\ddddot{x}"),
            ("\u20d6", r"\overleftarrow{x}"),
            ("\u20e1", r"\overleftrightarrow{x}"),
            ("\u20d1", "\\overset{\u20d1}{x}"),  # no LaTeX accent: keep it
            ("", "x"),
        ],
    )
    def test_accent_character(self, char, expected):
        elem = _wrap_in_omath(
            f'<m:acc><m:accPr><m:chr m:val="{char}"/></m:accPr>'
            "<m:e><m:r><m:t>x</m:t></m:r></m:e></m:acc>"
        )
        assert omml_to_latex(elem) == expected

    @pytest.mark.parametrize("acc_pr", ["", "<m:accPr/>"])
    def test_accent_without_character_is_a_hat(self, acc_pr):
        elem = _wrap_in_omath(
            f"<m:acc>{acc_pr}<m:e><m:r><m:t>x</m:t></m:r></m:e></m:acc>"
        )
        assert omml_to_latex(elem) == r"\hat{x}"

    def test_overline_via_bar(self):
        elem = _wrap_in_omath(
            "<m:bar>"
            '<m:barPr><m:pos m:val="top"/></m:barPr>'
            "<m:e><m:r><m:t>x</m:t></m:r></m:e>"
            "</m:bar>"
        )
        assert omml_to_latex(elem) == r"\overline{x}"

    def test_underline_via_bar(self):
        elem = _wrap_in_omath(
            "<m:bar>"
            '<m:barPr><m:pos m:val="bot"/></m:barPr>'
            "<m:e><m:r><m:t>x</m:t></m:r></m:e>"
            "</m:bar>"
        )
        assert omml_to_latex(elem) == r"\underline{x}"

    @pytest.mark.parametrize("bar_pr", ["", "<m:barPr/>"])
    def test_bar_without_position_is_an_underline_as_in_word(self, bar_pr):
        # Without m:pos, Office's bar is at the bottom
        # ([MS-OE376], note on ECMA-376 Part 4 7.1.2.84 pos).
        elem = _wrap_in_omath(
            f"<m:bar>{bar_pr}<m:e><m:r><m:t>x</m:t></m:r></m:e></m:bar>"
        )
        assert omml_to_latex(elem) == r"\underline{x}"

    @pytest.mark.parametrize(
        "group_pr",
        ["", "<m:groupChrPr/>", '<m:groupChrPr><m:pos m:val="bot"/></m:groupChrPr>'],
    )
    def test_group_character_without_chr_is_a_bottom_brace(self, group_pr):
        # ECMA-376 groupChrPr: when omitted, U+23DF is the character, at the bottom.
        elem = _wrap_in_omath(
            f"<m:groupChr>{group_pr}<m:e><m:r><m:t>a+b</m:t></m:r></m:e></m:groupChr>"
        )
        assert omml_to_latex(elem) == r"\underbrace{a+b}"

    def test_unicode_symbol_substitution(self):
        # ≤ should map to \leq.
        elem = _wrap_in_omath("<m:r><m:t>a\u2264b</m:t></m:r>")
        assert omml_to_latex(elem) == r"a\leq b"

    @pytest.mark.parametrize(
        "source,expected",
        [
            ("x∈R", r"x\in R"),
            ("∂f", r"\partial f"),
            ("a×b", r"a\times b"),
            ("a≤2", r"a\leq2"),
            ("a≤ b", r"a\leq b"),
            ("a≤(b)", r"a\leq(b)"),
            ("√x", r"\sqrt{}x"),
            (r"\alpha + x", r"\alpha + x"),
            ("\\alpha\\ ", "\\alpha\\ "),
        ],
    )
    def test_symbol_boundaries_in_one_text_node(self, source, expected):
        elem = _wrap_in_omath(f"<m:r><m:t>{source}</m:t></m:r>")
        assert omml_to_latex(elem) == expected

    def test_standalone_symbol(self):
        elem = _wrap_in_omath("<m:r><m:t>∞</m:t></m:r>")
        assert omml_to_latex(elem).rstrip() == r"\infty"

    @pytest.mark.parametrize(
        "inner",
        [
            "<m:r><m:t>a≤</m:t></m:r><m:r><m:t>b</m:t></m:r>",
            "<m:r><m:t>a≤</m:t><m:t>b</m:t></m:r>",
            "<m:r><m:t>a≤</m:t></m:r><m:box><m:e><m:r><m:t>b</m:t></m:r></m:e></m:box>",
            "<m:custom><m:r><m:t>a≤</m:t></m:r><m:r><m:t>b</m:t></m:r></m:custom>",
        ],
    )
    def test_symbol_boundaries_between_xml_nodes(self, inner):
        assert omml_to_latex(_wrap_in_omath(inner)) == r"a\leq b"

    def test_plain_variables_in_separate_runs_stay_adjacent(self):
        elem = _wrap_in_omath("<m:r><m:t>a</m:t></m:r><m:r><m:t>b</m:t></m:r>")
        assert omml_to_latex(elem) == "ab"

    @pytest.mark.parametrize("parts", [(r"\al", "pha"), (r"\in", "fty"), ("a", "bc")])
    def test_literal_latex_split_across_runs_is_preserved(self, parts):
        elem = _wrap_in_omath(
            "".join(f"<m:r><m:t>{part}</m:t></m:r>" for part in parts)
        )
        assert omml_to_latex(elem) == "".join(parts)

    def test_generated_control_word_at_end_of_nested_expression(self):
        elem = _wrap_in_omath(
            "<m:f><m:num><m:r><m:t>∞</m:t></m:r></m:num>"
            "<m:den><m:r><m:t>x</m:t></m:r></m:den></m:f>"
        )
        # A separator before a closing brace is harmless math whitespace.
        assert omml_to_latex(elem).replace(" ", "") == r"\frac{\infty}{x}"

    @pytest.mark.parametrize(
        ("border_box_pr", "expected"),
        [
            ("", r"\boxed{x}"),
            ("<m:borderBoxPr/>", r"\boxed{x}"),
            ('<m:borderBoxPr><m:hideTop m:val="1"/></m:borderBoxPr>', r"\boxed{x}"),
            ("<m:borderBoxPr><m:strikeBLTR/></m:borderBoxPr>", r"\cancel{\boxed{x}}"),
            (
                "<m:borderBoxPr><m:hideTop/><m:hideBot/><m:hideLeft/><m:hideRight/>"
                "<m:strikeBLTR/></m:borderBoxPr>",
                r"\cancel{x}",
            ),
            (
                "<m:borderBoxPr><m:hideTop/><m:hideBot/><m:hideLeft/><m:hideRight/>"
                "<m:strikeTLBR/></m:borderBoxPr>",
                r"\bcancel{x}",
            ),
            (
                "<m:borderBoxPr><m:hideTop/><m:hideBot/><m:hideLeft/><m:hideRight/>"
                '<m:strikeBLTR/><m:strikeTLBR m:val="1"/></m:borderBoxPr>',
                r"\xcancel{x}",
            ),
            (
                '<m:borderBoxPr><m:strikeBLTR m:val="0"/></m:borderBoxPr>',
                r"\boxed{x}",
            ),
        ],
    )
    def test_border_box_draws_its_sides_and_strikes(self, border_box_pr, expected):
        # Word's cancel is a border box with hidden sides and a strike; the
        # box and the strike were both dropped, so a cancelled term read as
        # a term that stays.
        elem = _wrap_in_omath(
            f"<m:borderBox>{border_box_pr}"
            "<m:e><m:r><m:t>x</m:t></m:r></m:e></m:borderBox>"
        )
        assert omml_to_latex(elem) == expected


def test_symbol_boundaries_survive_docx_extraction_and_enrichment(tmp_path):
    source = tmp_path / "relations.docx"
    source.write_bytes(
        _make_docx(
            "<m:oMath><m:r><m:t>x∈</m:t></m:r>" "<m:r><m:t>R</m:t></m:r></m:oMath>"
        )
    )

    extracted = extract_omml_equations(source)
    assert extracted[0]["text"] == r"x\in R"
    assert extracted[0]["text_format"] == "latex"

    enriched = enrich_content_list_with_docx_equations([], source)
    assert enriched[0]["text"] == r"x\in R"
    # Exact-string deduplication must compare against the corrected LaTeX.
    assert enrich_content_list_with_docx_equations(enriched, source) == enriched


class TestRobustness:
    """Malformed OMML and unknown-operator fallbacks should degrade gracefully."""

    def test_fraction_missing_numerator(self):
        elem = _wrap_in_omath("<m:f><m:den><m:r><m:t>b</m:t></m:r></m:den></m:f>")
        # Empty numerator, no exception.
        assert omml_to_latex(elem) == r"\frac{}{b}"

    def test_fraction_missing_denominator(self):
        elem = _wrap_in_omath("<m:f><m:num><m:r><m:t>a</m:t></m:r></m:num></m:f>")
        assert omml_to_latex(elem) == r"\frac{a}{}"

    def test_superscript_missing_base(self):
        elem = _wrap_in_omath("<m:sSup><m:sup><m:r><m:t>2</m:t></m:r></m:sup></m:sSup>")
        assert omml_to_latex(elem) == "{}^{2}"

    def test_radical_missing_base(self):
        elem = _wrap_in_omath("<m:rad></m:rad>")
        assert omml_to_latex(elem) == r"\sqrt{}"

    def test_unknown_nary_operator_preserved(self):
        # \u2A06 (N-ARY SQUARE UNION OPERATOR) is not in our table; the raw
        # Unicode character should survive instead of being rewritten to \int.
        elem = _wrap_in_omath(
            "<m:nary>"
            '<m:naryPr><m:chr m:val="\u2a06"/></m:naryPr>'
            "<m:e><m:r><m:t>x</m:t></m:r></m:e>"
            "</m:nary>"
        )
        assert omml_to_latex(elem) == "\u2a06 x"


class TestExtractFromDocx:
    """End-to-end extraction from in-memory DOCX archives."""

    def test_equation_preserves_field_results_without_instructions(self, tmp_path):
        path = tmp_path / "fields.docx"
        path.write_bytes(
            _make_docx(
                "<m:oMath><m:r><m:t>n=</m:t></m:r>"
                '<m:r><w:fldChar w:fldCharType="begin"/></m:r>'
                "<m:r><w:instrText> REF count </w:instrText></m:r>"
                '<m:r><w:fldChar w:fldCharType="separate"/></m:r>'
                "<m:r><w:t>17</w:t></m:r>"
                '<m:r><w:fldChar w:fldCharType="end"/></m:r>'
                "<m:r><m:t>(</m:t></m:r>"
                '<w:fldSimple w:instr=" SEQ Equation "><w:r><w:t>3</w:t></w:r></w:fldSimple>'
                "<m:r><m:t>)</m:t></m:r></m:oMath>"
            )
        )
        assert extract_omml_equations(path)[0]["text"] == "n=17(3)"

    def test_extracts_single_equation(self, tmp_path):
        docx = _make_docx(
            f"<m:oMath {NS_DECL}>"
            "<m:f>"
            "<m:num><m:r><m:t>1</m:t></m:r></m:num>"
            "<m:den><m:r><m:t>2</m:t></m:r></m:den>"
            "</m:f>"
            "</m:oMath>"
        )
        path = tmp_path / "single.docx"
        path.write_bytes(docx)
        result = extract_omml_equations(path)
        assert len(result) == 1
        assert result[0]["text"] == r"\frac{1}{2}"
        assert result[0]["text_format"] == "latex"
        assert result[0]["index"] == 0

    def test_strict_docx_keeps_math_properties_and_omits_deleted_equations(
        self, tmp_path
    ):
        math_ns = "http://purl.oclc.org/ooxml/officeDocument/math"
        declarations = (
            f'xmlns:m="{math_ns}" '
            'xmlns:w="http://purl.oclc.org/ooxml/wordprocessingml/main"'
        )
        docx = _make_docx(
            "<w:del><m:oMath><m:r><m:t>deleted</m:t></m:r></m:oMath></w:del>"
            "<m:oMath><m:f>"
            '<m:fPr><m:type m:val="noBar"/></m:fPr>'
            "<m:num><m:r><m:t>n</m:t></m:r></m:num>"
            "<m:den><m:r><m:t>k</m:t></m:r></m:den>"
            "</m:f></m:oMath>",
            ns_decl=declarations,
        )
        path = tmp_path / "strict.docx"
        path.write_bytes(docx)

        equations = extract_omml_equations(path)
        assert [eq["text"] for eq in equations] == [r"\genfrac{}{}{0pt}{}{n}{k}"]
        assert ET.fromstring(equations[0]["raw_omml"]).tag == f"{{{math_ns}}}oMath"

    def test_strict_word_runs_and_visible_radical_degree(self):
        equation = ET.fromstring(
            '<m:oMath xmlns:m="http://purl.oclc.org/ooxml/officeDocument/math" '
            'xmlns:w="http://purl.oclc.org/ooxml/wordprocessingml/main">'
            "<w:r><w:rPr><w:vanish/></w:rPr><w:t>draft</w:t></w:r>"
            '<w:r><w:rPr><w:vanish w:val="off"/></w:rPr><w:t>x=</w:t></w:r>'
            '<m:rad><m:radPr><m:degHide m:val="0"/></m:radPr>'
            "<m:deg><m:r><m:t>3</m:t></m:r></m:deg>"
            "<m:e><m:r><m:t>y</m:t></m:r></m:e></m:rad></m:oMath>"
        )
        assert omml_to_latex(equation) == r"x=\sqrt[3]{y}"

    def test_extracts_multiple_equations_in_order(self, tmp_path):
        eq1 = f"<m:oMath {NS_DECL}><m:r><m:t>a+b</m:t></m:r></m:oMath>"
        eq2 = (
            f"<m:oMath {NS_DECL}>"
            "<m:sSup>"
            "<m:e><m:r><m:t>x</m:t></m:r></m:e>"
            "<m:sup><m:r><m:t>2</m:t></m:r></m:sup>"
            "</m:sSup>"
            "</m:oMath>"
        )
        path = tmp_path / "two.docx"
        path.write_bytes(_make_docx(eq1 + eq2))
        result = extract_omml_equations(path)
        assert [eq["text"] for eq in result] == ["a+b", "{x}^{2}"]
        assert [eq["index"] for eq in result] == [0, 1]

    @pytest.mark.parametrize("revision", ["del", "moveFrom"])
    def test_skips_an_equation_removed_with_track_changes(self, tmp_path, revision):
        # A whole equation deleted, or moved away, with track changes on is no
        # longer in the document; the one moved to its new place is.
        removed = (
            f'<w:{revision} w:id="1" w:author="A">'
            "<m:oMath><m:r><m:t>old</m:t></m:r></m:oMath>"
            f"</w:{revision}>"
        )
        kept = "<m:oMath><m:r><m:t>new</m:t></m:r></m:oMath>"
        path = tmp_path / "revised.docx"
        path.write_bytes(_make_docx(removed + kept))
        assert [eq["text"] for eq in extract_omml_equations(path)] == ["new"]

    def test_keeps_document_order_across_paragraphs(self, tmp_path):
        equations = "".join(
            f"<m:oMath><m:r><m:t>e{i}</m:t></m:r></m:oMath></w:p><w:p>"
            for i in range(300)
        )
        path = tmp_path / "many.docx"
        path.write_bytes(_make_docx(equations))
        result = extract_omml_equations(path)
        assert [eq["text"] for eq in result] == [f"e{i}" for i in range(300)]
        assert [eq["index"] for eq in result] == list(range(300))

    def test_missing_file_raises(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            extract_omml_equations(tmp_path / "nope.docx")

    def test_invalid_zip_raises_value_error(self, tmp_path):
        path = tmp_path / "bad.docx"
        path.write_bytes(b"not a zip")
        with pytest.raises(ValueError, match="not a valid ZIP"):
            extract_omml_equations(path)

    def test_zip_without_document_xml_raises_value_error(self, tmp_path):
        path = tmp_path / "empty.docx"
        with zipfile.ZipFile(path, "w") as zf:
            zf.writestr("other.xml", "<root/>")
        with pytest.raises(ValueError, match="word/document.xml"):
            extract_omml_equations(path)


class TestEnrichContentList:
    """Tests for the content-list enrichment helper."""

    def test_appends_extracted_equations(self, tmp_path):
        path = tmp_path / "doc.docx"
        path.write_bytes(
            _make_docx(
                f"<m:oMath {NS_DECL}>"
                "<m:f>"
                "<m:num><m:r><m:t>p</m:t></m:r></m:num>"
                "<m:den><m:r><m:t>q</m:t></m:r></m:den>"
                "</m:f>"
                "</m:oMath>"
            )
        )
        original = [
            {"type": "text", "text": "Hello", "page_idx": 0},
            {"type": "text", "text": "World", "page_idx": 3},
        ]
        enriched = enrich_content_list_with_docx_equations(original, path)
        # Original list is untouched.
        assert len(original) == 2
        # Enriched list has one extra equation block at the end with the
        # last page index inherited.
        assert len(enriched) == 3
        eq_block = enriched[-1]
        assert eq_block["type"] == "equation"
        assert eq_block["text"] == r"\frac{p}{q}"
        assert eq_block["text_format"] == "latex"
        assert eq_block["page_idx"] == 3
        assert eq_block["_source"] == "omml_extractor"

    def test_deduplicates_against_existing_equations(self, tmp_path):
        path = tmp_path / "dup.docx"
        path.write_bytes(
            _make_docx(f"<m:oMath {NS_DECL}><m:r><m:t>x+y</m:t></m:r></m:oMath>")
        )
        original = [
            {
                "type": "equation",
                "text": "x+y",
                "text_format": "latex",
                "page_idx": 0,
            },
        ]
        enriched = enrich_content_list_with_docx_equations(original, path)
        # No new block added because the equation is already present.
        assert len(enriched) == 1
        assert enriched[0]["text"] == "x+y"

    def test_can_disable_deduplication(self, tmp_path):
        path = tmp_path / "dup2.docx"
        path.write_bytes(
            _make_docx(f"<m:oMath {NS_DECL}><m:r><m:t>x+y</m:t></m:r></m:oMath>")
        )
        original = [
            {
                "type": "equation",
                "text": "x+y",
                "text_format": "latex",
                "page_idx": 0,
            },
        ]
        enriched = enrich_content_list_with_docx_equations(
            original, path, deduplicate_existing_equations=False
        )
        assert len(enriched) == 2
        assert enriched[1]["_source"] == "omml_extractor"

    def test_empty_extraction_returns_copy(self, tmp_path):
        # DOCX with no equations.
        path = tmp_path / "noeq.docx"
        path.write_bytes(_make_docx(""))
        original = [{"type": "text", "text": "Hi", "page_idx": 0}]
        enriched = enrich_content_list_with_docx_equations(original, path)
        assert enriched == original
        # Should be a copy, not the same list object.
        assert enriched is not original
