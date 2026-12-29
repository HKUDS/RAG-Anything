"""Unit tests for token budgeting and structure-preserving table truncation (Issue #83).

Verifies that:
1. Tables and equations exceeding token budgets are truncated defensively.
2. Markdown table structure (header row and separator) is preserved while retaining
   data rows up to the configured token budget.
3. HTML tables are truncated at row boundaries and closed cleanly.
4. An explicit structural summary marker is appended documenting the omitted rows.
5. End-to-end captioning functions receive bounded prompts preventing LLM context overflows.
"""

from unittest.mock import AsyncMock, MagicMock

import pytest

from raganything.config import RAGAnythingConfig
from raganything.modalprocessors import EquationModalProcessor, TableModalProcessor


def create_mock_lightrag(tokenizer=None):
    lr = MagicMock()
    lr.text_chunks = MagicMock()
    lr.chunks_vdb = MagicMock()
    lr.entities_vdb = MagicMock()
    lr.relationships_vdb = MagicMock()
    lr.chunk_entity_relation_graph = MagicMock()
    lr.embedding_func = MagicMock()
    lr.llm_model_func = MagicMock()
    lr._build_global_config = MagicMock(return_value={})
    lr.llm_response_cache = MagicMock()
    lr.tokenizer = tokenizer
    return lr


def test_config_token_budget_defaults():
    config = RAGAnythingConfig()
    assert config.max_table_tokens == 0
    assert config.max_modal_content_tokens == 0


@pytest.mark.parametrize("kind", ["markdown", "html", "equation"])
def test_explicit_budget_counts_the_marker_and_multibyte_text(kind):
    from raganything.token_budget import truncate_table, truncate_text

    def count(text):
        return len(text.encode("utf-8"))

    budget = 300
    if kind == "equation":
        result = truncate_text(
            "变量甲乙丙" * 200, budget, count, "\n[... truncated ...]"
        )
    else:
        content = (
            ("| 项目 | 数量 |\n|---|---|\n" + "| 中文项目 | 42 |\n" * 100)
            if kind == "markdown"
            else (
                "<table><tr><th>项目</th><th>数量</th></tr>"
                + "<tr><td>中文项目</td><td>42</td></tr>" * 100
                + "</table>"
            )
        )
        result = truncate_table(content, budget, count)
    assert count(result) <= budget
    assert "�" not in result


@pytest.mark.asyncio
async def test_budget_too_small_is_an_error_and_never_a_successful_caption():
    from raganything.token_budget import TokenBudgetError

    model = AsyncMock()
    processor = TableModalProcessor(create_mock_lightrag(), model, max_table_tokens=1)
    with pytest.raises(TokenBudgetError, match="header"):
        await processor.generate_description_only(
            {"table_body": "| Long header |\n|---|\n" + "| a value |\n" * 20}, "table"
        )
    model.assert_not_called()


def test_table_small_markdown_passes_through():
    lr = create_mock_lightrag()
    proc = TableModalProcessor(
        lightrag=lr, modal_caption_func=AsyncMock(), max_table_tokens=100
    )
    small_md = "| A | B |\n|---|---|\n| 1 | 2 |\n| 3 | 4 |"
    truncated = proc._truncate_table_for_context(small_md)
    assert truncated == small_md


def test_table_large_markdown_structure_preserved():
    lr = create_mock_lightrag()
    # Token budget of 50 tokens (approx 200 chars)
    proc = TableModalProcessor(
        lightrag=lr, modal_caption_func=AsyncMock(), max_table_tokens=50
    )

    rows = [
        f"| Item {i} | Category {i} | Description for value {i} in table |"
        for i in range(100)
    ]
    large_md = "| ID | Name | Details |\n|---|---|---|\n" + "\n".join(rows)

    truncated = proc._truncate_table_for_context(large_md)

    # Header and separator MUST be preserved
    assert "| ID | Name | Details |" in truncated
    assert "|---|---|---|" in truncated

    # Truncation marker must be present with row counts
    assert "rows omitted for LLM context window budget" in truncated
    assert "total rows: 100" in truncated

    # Total token count must be within reasonable bounds
    assert proc._count_tokens(truncated) <= 65


@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"])
def test_markdown_budget_never_splits_a_cell_at_a_unicode_separator(newline):
    from raganything.token_budget import truncate_table

    rows = [
        "| Name | Value |",
        "| --- | --- |",
        "| A\u2028B | 42 |",
        "| C | " + "x" * 200 + " |",
    ]
    result = truncate_table(newline.join(rows) + newline, 120, len)

    assert result.startswith("\n".join(rows[:3]) + "\n")
    assert "1 rows omitted" in result
    assert "total rows: 2" in result
    assert len(result) <= 120


@pytest.mark.parametrize("padding", ["\n", "\r\n  \r\n", "\r\t\r"])
def test_padded_markdown_table_keeps_header_and_counts_only_data_rows(padding):
    from raganything.token_budget import TokenBudgetError, truncate_table

    header = "| Name | Score |\n| --- | --- |"
    body = padding + header + "\n| A | 1 |\n| B | " + "x" * 200 + " |" + padding
    assert truncate_table(body, 500, len) == body
    result = truncate_table(body, 120, len)
    assert result.startswith(header + "\n| A | 1 |\n")
    assert "total rows: 2" in result
    with pytest.raises(TokenBudgetError):
        truncate_table(body, 65, len)


def test_table_large_html_structure_preserved():
    lr = create_mock_lightrag()
    proc = TableModalProcessor(
        lightrag=lr, modal_caption_func=AsyncMock(), max_table_tokens=60
    )

    html_rows = [
        f"<tr><td>{i}</td><td>Value_{i}</td><td>Extra long text details for row {i}</td></tr>"
        for i in range(80)
    ]
    large_html = (
        "<table><thead><tr><th>ID</th><th>Val</th><th>Desc</th></tr></thead><tbody>\n"
        + "\n".join(html_rows)
        + "</tbody></table>"
    )

    truncated = proc._truncate_table_for_context(large_html)

    # Header must be present
    assert "<th>ID</th>" in truncated
    # Closing tags and comments must be present
    assert "rows omitted for context budget" in truncated
    assert "</tbody></table>" in truncated


def test_table_disable_truncation():
    lr = create_mock_lightrag()
    proc = TableModalProcessor(
        lightrag=lr, modal_caption_func=AsyncMock(), max_table_tokens=0
    )
    large_text = "| Col |\n|---|\n" + "\n".join([f"| row {i} |" for i in range(200)])
    # When max_table_tokens is 0, no truncation occurs
    assert proc._truncate_table_for_context(large_text) == large_text


def test_equation_truncation():
    lr = create_mock_lightrag()
    proc = EquationModalProcessor(
        lightrag=lr, modal_caption_func=AsyncMock(), max_modal_content_tokens=30
    )

    long_eq = "x = " + " + ".join([f"a_{i} * y_{i}" for i in range(100)])
    truncated = proc._truncate_equation_for_context(long_eq)

    assert "equation truncated to ~30 tokens" in truncated
    assert len(truncated) < len(long_eq)


@pytest.mark.asyncio
async def test_table_generate_description_only_respects_token_budget():
    lr = create_mock_lightrag()
    caption_calls = []

    async def mock_caption(prompt, system_prompt=None):
        caption_calls.append(prompt)
        return '{"detailed_description": "Analyzed table", "entity_info": {"entity_name": "T1", "entity_type": "table", "summary": "Sum"}}'

    proc = TableModalProcessor(
        lightrag=lr, modal_caption_func=mock_caption, max_table_tokens=80
    )

    rows = [
        f"| Row {i} | Value {i * 10} | Extremely descriptive narrative for line {i} |"
        for i in range(150)
    ]
    massive_table = "| Col A | Col B | Col C |\n|---|---|---|\n" + "\n".join(rows)

    desc, entity_info = await proc.generate_description_only(
        modal_content={"table_body": massive_table},
        content_type="table",
    )

    assert len(caption_calls) == 1
    prompt_sent = caption_calls[0]

    # Verify the table in the prompt was truncated and includes the summary marker
    assert "rows omitted for LLM context window budget" in prompt_sent
    assert desc == "Analyzed table"
    assert entity_info["entity_name"] == "T1 (table)"


def test_html_table_with_thead_and_row_header_th_truncates():
    from raganything.token_budget import truncate_table

    # pandas.DataFrame.to_html() emits <th> inside every <tbody> row as the row index.
    pandas_html = (
        "<table><thead><tr><th></th><th>Val</th></tr></thead><tbody>"
        + "".join(f"<tr><th>row_{i}</th><td>{i}</td></tr>" for i in range(40))
        + "</tbody></table>"
    )
    truncated = truncate_table(pandas_html, 300, len)
    assert len(truncated) <= 300
    assert "<tr><th></th><th>Val</th></tr>" in truncated
    assert "<tr><th>row_0</th><td>0</td></tr>" in truncated
    assert "rows omitted for context budget; total rows: 40" in truncated

    # Multi-row <thead> (including a corner <td>) must keep all <thead> rows and truncate <tbody>.
    multi_thead_html = (
        "<table><thead>"
        '<tr><td></td><th colspan="2">2026</th></tr>'
        "<tr><th>Metric</th><th>Q1</th><th>Q2</th></tr>"
        "</thead><tbody>"
        + "".join(
            f"<tr><th>m_{i}</th><td>{i}</td><td>{i + 1}</td></tr>" for i in range(30)
        )
        + "</tbody></table>"
    )
    truncated_multi = truncate_table(multi_thead_html, 400, len)
    assert len(truncated_multi) <= 400
    assert '<tr><td></td><th colspan="2">2026</th></tr>' in truncated_multi
    assert "<tr><th>Metric</th><th>Q1</th><th>Q2</th></tr>" in truncated_multi
    assert "<tr><th>m_0</th><td>0</td><td>1</td></tr>" in truncated_multi
    assert "rows omitted for context budget; total rows: 30" in truncated_multi


def test_html_budget_keeps_scoped_column_headers_with_empty_corner():
    from raganything.token_budget import TokenBudgetError, truncate_table

    header = (
        '<tr><td></td><th scope="col" colspan="2">Quarter</th></tr>'
        "<tr><th>Metric</th><th>Q1</th><th>Q2</th></tr>"
    )
    row = '<tr><th scope="row">Sales</th><td>2</td><td>3</td></tr>'
    body = "<table>" + header + row * 10 + "</table>"
    expected = (
        "<table><tbody>"
        + header
        + "<!-- 10 rows omitted for context budget; total rows: 10 -->"
        + "</tbody></table>"
    )
    assert truncate_table(body, len(expected), len) == expected
    with pytest.raises(TokenBudgetError, match="header"):
        truncate_table(body, len(expected) - 1, len)


def test_html_budget_counts_row_labels_as_data_even_without_td():
    from raganything.token_budget import truncate_table

    header = "<tr><th>Region</th><th>Year</th></tr>"
    label = '<tr><th scope="row" colspan="2">EMEA</th></tr>'
    row = '<tr><th scope="row">Paris</th><td>2025</td></tr>'
    body = "<table>" + header + label + row * 9 + "</table>"
    result = truncate_table(body, 240, len)
    assert header + label in result
    assert "total rows: 10" in result


def test_html_budget_handles_data_cells_with_optional_end_tags():
    from raganything.token_budget import truncate_table

    header = "<tr><th>City</th><th>Year</th></tr>"
    row = "<tr><th>Paris</th><td>2025</tr>"
    body = "<table>" + header + row * 10 + "</table>"
    result = truncate_table(body, 200, len)
    assert header + row in result
    assert "total rows: 10" in result


def test_html_table_without_thead_distinguishes_column_and_row_headers():
    from raganything.token_budget import truncate_table

    # Pure <th> leading column headers followed by W3C <th scope="row"> + <td> data rows.
    row_header_html = (
        "<table>"
        '<tr><th rowspan="2">Metric</th><th colspan="2">Quarter</th></tr>'
        "<tr><th>Q1</th><th>Q2</th></tr>"
        + "".join(
            f'<tr><th scope="row">Item {i}</th><td>{i}</td><td>{i * 2}</td></tr>'
            for i in range(30)
        )
        + "</table>"
    )
    truncated = truncate_table(row_header_html, 450, len)
    assert len(truncated) <= 450
    assert (
        '<tr><th rowspan="2">Metric</th><th colspan="2">Quarter</th></tr>' in truncated
    )
    assert "<tr><th>Q1</th><th>Q2</th></tr>" in truncated
    assert '<tr><th scope="row">Item 0</th><td>0</td><td>0</td></tr>' in truncated
    assert "rows omitted for context budget; total rows: 30" in truncated

    # Headless key-value table where every row has <th> + <td> keeps the first row and truncates.
    kv_html = (
        "<table>"
        + "".join(f"<tr><th>Key {i}</th><td>Value {i}</td></tr>" for i in range(30))
        + "</table>"
    )
    truncated_kv = truncate_table(kv_html, 300, len)
    assert len(truncated_kv) <= 300
    assert "<tr><th>Key 0</th><td>Value 0</td></tr>" in truncated_kv
    assert "rows omitted for context budget; total rows: 29" in truncated_kv


@pytest.mark.parametrize(
    "placeholder", ["<table_name>", "<table-name>", "<table1>", "<tables>"]
)
def test_markdown_table_with_angle_bracket_placeholders_stays_markdown(placeholder):
    from raganything.token_budget import truncate_table

    md = (
        "| Op | SQL |\n"
        "| --- | --- |\n"
        + f"| Read | SELECT * FROM {placeholder} |\n"
        + "| Row | data |\n" * 19
    )
    truncated = truncate_table(md, 250, len)
    assert len(truncated) <= 250
    assert truncated.startswith("| Op | SQL |\n| --- | --- |\n")
    assert f"SELECT * FROM {placeholder}" in truncated
    assert "rows omitted for LLM context window budget; total rows: 20" in truncated


@pytest.mark.parametrize(
    "comment",
    [
        "<!-- old row\n<tr><td>obsolete</td></tr> -->",
        "<!-- <table><tr><td>obsolete</td></tr></table> -->",
    ],
)
def test_html_table_budget_ignores_commented_out_rows(comment):
    from raganything.token_budget import truncate_table

    header = "<tr><th>City</th></tr>"
    body = f"<table>{comment}{header}" + "<tr><td>Paris</td></tr>" * 30 + "</table>"
    assert truncate_table(body, len(body), len) == body
    result = truncate_table(body, 200, len)
    assert len(result) <= 200
    assert "obsolete" not in result
    assert header in result and "Paris" in result
    assert "total rows: 30" in result


def test_real_nested_and_empty_html_tables_still_raise():
    from raganything.token_budget import TokenBudgetError, truncate_table

    nested = (
        "<table><tr><td><table><tr><td>inner</td></tr></table></td></tr></table>"
        + "<!-- pad -->" * 20
    )
    with pytest.raises(TokenBudgetError, match="nested or multiple tables"):
        truncate_table(nested, 50, len)

    empty = "<table>" + " " * 100 + "</table>"
    with pytest.raises(TokenBudgetError, match="no complete rows"):
        truncate_table(empty, 50, len)
