"""Opt-in limits for model input bodies, preserving complete table rows."""

import re

# Consume start tags whole so a literal <!-- inside a quoted attribute
# cannot turn the rest of the table into a comment.
_HTML_TAG_OR_COMMENT_RE = re.compile(
    r"""<[a-zA-Z](?:[^<>"']|"[^"]*"|'[^']*')*>|<!--.*?(?:-->|\Z)""", re.DOTALL
)
_TABLE_OPEN_RE = re.compile(r"<table(?=[\s>/])", re.IGNORECASE)
_TR_RE = re.compile(r"<tr(?=[\s>/])[^>]*>.*?</tr\s*>", re.IGNORECASE | re.DOTALL)
_THEAD_RE = re.compile(
    r"<thead(?=[\s>/])[^>]*>(.*?)</thead\s*>", re.IGNORECASE | re.DOTALL
)
_TH_RE = re.compile(r"<th(?=[\s>/])", re.IGNORECASE)
_TD_RE = re.compile(r"<td(?=[\s>/])", re.IGNORECASE)
_CAPTION_RE = re.compile(
    r"<caption(?=[\s>/])[^>]*>.*?</caption\s*>", re.IGNORECASE | re.DOTALL
)


class TokenBudgetError(ValueError):
    """The requested budget cannot contain the mandatory structure and marker."""


def truncate_text(text, budget, count_tokens, marker):
    if budget <= 0 or count_tokens(text) <= budget:
        return text
    if count_tokens(marker) > budget:
        raise TokenBudgetError(
            "Token budget is too small for the truncation marker; increase it or use 0"
        )
    low, high = 0, len(text)
    while low < high:
        mid = (low + high + 1) // 2
        if count_tokens(text[:mid] + marker) <= budget:
            low = mid
        else:
            high = mid - 1
    return text[:low] + marker


def _fit_rows(rows, render, budget, count_tokens):
    # Formatting can remove overhead without dropping any rows.
    complete = render(len(rows))
    if count_tokens(complete) <= budget:
        return complete
    if count_tokens(render(0)) > budget:
        raise TokenBudgetError(
            "Token budget cannot fit the table header and omission marker; increase it or use 0"
        )
    low, high = 0, len(rows) - 1
    while low < high:
        mid = (low + high + 1) // 2
        if count_tokens(render(mid)) <= budget:
            low = mid
        else:
            high = mid - 1
    return render(low)


def _html_header_row_count(body, rows):
    thead = _THEAD_RE.search(body)
    if thead and not _TR_RE.search(body[: thead.start()]):
        thead_rows = _TR_RE.findall(thead.group(1))
        if thead_rows:
            return len(thead_rows)
    header_count = 0
    for row in rows:
        if not _TH_RE.search(row) or _TD_RE.search(row):
            break
        header_count += 1
    return max(1, header_count)


def strip_html_comments(body: str) -> str:
    """Remove comments before matching HTML rows or table boundaries."""
    if "<!--" not in body:
        return body
    return _HTML_TAG_OR_COMMENT_RE.sub(
        lambda match: "" if match[0].startswith("<!--") else match[0], body
    )


def truncate_table(body, budget, count_tokens):
    if budget <= 0 or count_tokens(body) <= budget:
        return body
    # Padding around a pipe table is neither its header nor a data row.
    # Keep the original whitespace for plain text and under-budget inputs.
    stripped = body.strip(" \t\r\n")
    if stripped.startswith("|") and stripped.endswith("|"):
        body = stripped
    # A commented-out row would become visible when rebuilt without its
    # surrounding comment. Ignore it before counting tables or finding rows.
    html = strip_html_comments(body)

    # Markdown ends rows only at CR/LF. splitlines() also cuts cells at U+2028.
    # Detect Markdown pipe tables before scanning for <table> tags so cells
    # mentioning literal HTML (e.g. `<table>`) stay in Markdown mode.
    lines = re.split(r"\r\n?|\n", body)
    if not lines[-1]:
        lines.pop()
    if (
        not _TABLE_OPEN_RE.match(html.lstrip())
        and len(lines) >= 2
        and "|" in lines[0]
        and "-" in lines[1]
        and re.fullmatch(r"[\s|:\-]+", lines[1])
    ):
        header, data = "\n".join(lines[:2]), lines[2:]

        def render(n):
            omitted = len(data) - n
            marker = (
                f"\n[... {omitted} rows omitted for LLM context window budget; total rows: {len(data)} ...]"
                if omitted
                else ""
            )
            return header + "\n" + "\n".join(data[:n]) + marker

        return _fit_rows(data, render, budget, count_tokens)
    table_tags = _TABLE_OPEN_RE.findall(html)
    if table_tags:
        if len(table_tags) != 1:
            raise TokenBudgetError(
                "Split nested or multiple tables before applying a token budget"
            )
        rows = _TR_RE.findall(html)
        if not rows:
            raise TokenBudgetError("HTML table has no complete rows to retain")
        header_count = _html_header_row_count(html, rows)
        header, data = "".join(rows[:header_count]), rows[header_count:]
        caption = _CAPTION_RE.search(html)

        def render(n):
            omitted = len(data) - n
            marker = (
                f"<!-- {omitted} rows omitted for context budget; total rows: {len(data)} -->"
                if omitted
                else ""
            )
            return (
                "<table>"
                + (caption.group() if caption else "")
                + "<tbody>"
                + header
                + "".join(data[:n])
                + marker
                + "</tbody></table>"
            )

        return _fit_rows(data, render, budget, count_tokens)

    lines = body.splitlines()
    if len(lines) > 1:
        header, data = lines[0], lines[1:]

        def render(n):
            omitted = len(data) - n
            marker = (
                f"\n[... {omitted} lines omitted for context budget ...]"
                if omitted
                else ""
            )
            return header + "\n" + "\n".join(data[:n]) + marker

        return _fit_rows(data, render, budget, count_tokens)
    return truncate_text(body, budget, count_tokens, "\n[... content truncated ...]")
