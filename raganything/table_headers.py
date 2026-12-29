"""Column header detection shared by HTML table merging and token budgeting."""

import re

_HTML_HEADER_SCOPE_RE = re.compile(
    r"<th\b[^>]*\sscope\s*=\s*['\"]?(row|col)(?:group)?\b", re.IGNORECASE
)
_EMPTY_TD_RE = re.compile(r"<td(?=[\s>])[^>]*>\s*</td\s*>", re.IGNORECASE)
_TD_RE = re.compile(r"<td(?=[\s>/])", re.IGNORECASE)


def leading_column_headers(rows: list[str]) -> int:
    """Count leading header rows when a table has no explicit thead."""
    for index, row in enumerate(rows):
        if not re.search(r"<th(?=[\s>/])", row, re.IGNORECASE):
            return index
        scopes = {scope.lower() for scope in _HTML_HEADER_SCOPE_RE.findall(row)}
        if "row" in scopes:
            return index

        # A column header can have an empty corner cell. Otherwise, mixed
        # th/td rows may be data with row labels, even when the text repeats.
        if "col" in scopes:
            row = _EMPTY_TD_RE.sub("", row)
        if _TD_RE.search(row):
            return index
    return len(rows)
