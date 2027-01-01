"""Tests for multi-page table continuation merging (Issues #424 & #100)."""

import pytest

from raganything.config import RAGAnythingConfig
from raganything.utils import merge_continued_tables


class TestMergeContinuedTables:
    """Unit tests for merge_continued_tables helper in raganything.utils."""

    def test_empty_or_single_table_untouched(self):
        assert merge_continued_tables([]) == []
        single = [
            {
                "type": "table",
                "table_body": "| a | b |\n|---|---|\n| 1 | 2 |",
                "page_idx": 0,
            }
        ]
        assert merge_continued_tables(single) == single

    @pytest.mark.parametrize("nested_page", [0, 1])
    def test_nested_html_rows_stay_with_their_parent(self, nested_page):
        tables = []
        for page in range(2):
            nested = "<TABLE><tr><td>detail</td></tr></TABLE>"
            detail = nested if page == nested_page else ""
            tables.append(
                {
                    "type": "table",
                    "page_idx": page,
                    "table_caption": ["Continued"] if page else [],
                    "table_body": (
                        "<table><tr><th>Month</th></tr>"
                        f"<tr><td>{page}{detail} subtotal</td></tr></table>"
                    ),
                }
            )

        assert merge_continued_tables(tables) == tables

    def test_continuation_follows_all_html_row_groups(self):
        header = "<thead><tr><th>Month</th></tr></thead>"
        first = "<tbody><tr><td>January</td></tr></tbody>"
        second = "<tbody><tr><td>February</td></tr></tbody>"
        third = "<tbody><tr><td>March</td></tr></tbody>"
        tables = [
            {
                "type": "table",
                "page_idx": 0,
                "table_body": f"<table>{header}{first}{second}</table>",
            },
            {
                "type": "table",
                "page_idx": 1,
                "table_caption": ["Continued"],
                "table_body": f"<table>{header}{third}</table>",
            },
        ]

        (merged,) = merge_continued_tables(tables)
        body = merged["table_body"]
        assert body.count("Month") == 1
        assert body.index("January") < body.index("February") < body.index("March")

    @pytest.mark.parametrize(
        "hidden",
        [
            "<!-- old row\n<tr><td>obsolete</td></tr> -->",
            "<!-- <table><tr><td>obsolete</td></tr></table> -->",
        ],
    )
    def test_html_continuation_ignores_commented_rows_and_closing_tags(self, hidden):
        header = "<tr><th>Month</th></tr>"
        first = "<tr><td>January</td></tr>"
        second = '<tr><td title="HTML begins with <!--">February</td></tr>'
        third = "<tr><td>March</td></tr>"
        tables = [
            {
                "type": "table",
                "page_idx": 0,
                "table_body": (
                    f"<table><tbody>{header}{first}</tbody><!-- </tbody> --></table>"
                ),
            },
            {
                "type": "table",
                "page_idx": 1,
                "table_caption": ["Continued"],
                "table_body": f"<table><tbody>{header}{hidden}{second}{third}</tbody></table>",
            },
        ]

        (merged,) = merge_continued_tables(tables)
        body = merged["table_body"]
        assert "obsolete" not in body
        assert body.count("Month") == 1
        assert second in body
        assert body.index("January") < body.index("February") < body.index("March")
        assert body.index("March") < body.index("</tbody>")

    def test_commented_table_does_not_promote_a_cell_example_to_a_table(self):
        example = "<table><tr><td>sample</td></tr></table>"
        tables = [
            {
                "type": "table",
                "page_idx": page,
                "table_caption": ["Continued"] if page else [],
                "table_data": [
                    ["Month", "Example"],
                    [month, example + ("<!-- <table>old</table> -->" if page else "")],
                ],
            }
            for page, month in enumerate(("January", "February"))
        ]

        assert merge_continued_tables(tables) == tables

    @pytest.mark.parametrize("form", ["grid", "markdown", "first_cell", "last_cell"])
    def test_html_examples_stay_in_their_markdown_cells(self, form):
        tables = []
        expected = []
        for page, month in enumerate(("January", "February")):
            hidden = "<!-- <tr><td>obsolete</td></tr> -->" if page else ""
            example = f"<table>{hidden}<tr><td>USD</td><td>{10 * (page + 1)}</td></tr></table>"
            item = {
                "type": "table",
                "page_idx": page,
                "table_caption": ["Continued"] if page else [],
            }
            if form == "grid":
                item["table_data"] = [[month, example]]
                expected.append(f"| {month} | {example} |")
            else:
                row = (
                    f"{example} | {month}"
                    if form == "first_cell"
                    else f"{month} | {example}"
                )
                header = "Month | Example\n--- | ---\n" if form == "markdown" else ""
                item["table_body"] = header + row
                expected.append(row)
            tables.append(item)

        (merged,) = merge_continued_tables(tables)
        lines = merged["table_body"].splitlines()
        assert [line for line in lines if "<table>" in line] == expected

    @pytest.mark.parametrize(
        "wrapper",
        [
            '<div title="2025 > 2024 | USD">{}</div>',
            "<figure><figcaption>Sales | USD</figcaption>{}</figure>",
            "<div><div>Sales | USD</div>{}</div>",
            "<figure><figcaption>Sales | USD</figcaption>{}</figure >",
        ],
    )
    def test_wrapped_html_with_pipes_only_merges_matching_columns(self, wrapper):
        tables = []
        for page, month in enumerate(("January", "February")):
            tables.append(
                {
                    "type": "table",
                    "page_idx": page,
                    "table_caption": ["Continued"] if page else [],
                    "table_body": wrapper.format(
                        f"<table><tr><td>{month} | 30</td></tr></table>"
                    ),
                }
            )

        (merged,) = merge_continued_tables(tables)
        assert merged["table_body"].count("<table>") == 1
        assert "February | 30" in merged["table_body"]

        tables[1]["table_body"] = wrapper.format(
            "<table><tr><td>February | 30</td><td>total</td></tr></table>"
        )
        assert merge_continued_tables(tables) == tables

    def test_incompatible_html_tables_with_commented_pipes_stay_separate(self):
        hidden = "<!-- <table><tr><td>A | B</td></tr></table> -->"
        tables = [
            {
                "type": "table",
                "page_idx": page,
                "table_caption": ["Continued"] if page else [],
                "table_body": f"<table>{hidden}<tr><td>{page}</td>{extra}</tr></table>",
            }
            for page, extra in enumerate(("<td>total</td>", ""))
        ]

        assert merge_continued_tables(tables) == tables

    def test_markdown_page_break_preserves_unicode_inside_cells(self):
        header = "| City | Note |\r\n| --- | --- |"
        first = "| Oslo | Paid\u2028in full |"
        second = "| Lima | Due\u0085tomorrow |"
        pages = [
            {
                "type": "table",
                "table_body": header + "\r" + row,
                "table_caption": ["Sales (continued)" if index else "Sales"],
                "page_idx": index,
            }
            for index, row in enumerate((first, second))
        ]

        (table,) = merge_continued_tables(pages)
        assert table["table_body"].split("\n") == [*header.split("\r\n"), first, second]

    def test_merge_two_page_markdown_table_with_repeated_header(self):
        content_list = [
            {
                "type": "table",
                "table_body": "| Column A | Column B |\n| --- | --- |\n| row 1 A | row 1 B |",
                "table_caption": ["Financial Summary"],
                "table_footnote": ["In thousands USD"],
                "page_idx": 0,
            },
            {
                "type": "table",
                "table_body": "| Column A | Column B |\n| --- | --- |\n| -- | -- |\n| row 2 A | row 2 B |",
                "table_caption": ["Financial Summary (continued)"],
                "page_idx": 1,
            },
        ]

        merged = merge_continued_tables(content_list)
        assert len(merged) == 1
        table = merged[0]
        assert table["page_idx"] == 0
        assert table["page_idx_end"] == 1
        assert table["table_caption"] == ["Financial Summary"]
        assert table["table_footnote"] == ["In thousands USD"]
        assert "row 1 A" in table["table_body"]
        assert "row 2 A" in table["table_body"]
        # Repeated header in second part should be deduplicated
        assert table["table_body"].count("Column A") == 1
        # Missing values in the body are data, even when every cell is dashes.
        assert table["table_body"].count("| --- | --- |") == 1
        assert "| -- | -- |\n| row 2 A | row 2 B |" in table["table_body"]

    def test_merge_across_ignorable_continuation_text(self):
        content_list = [
            {
                "type": "table",
                "table_body": "| Header 1 | Header 2 |\n| --- | --- |\n| Data 1 | Data 2 |",
                "table_caption": ["Sales Data"],
                "page_idx": 2,
            },
            {
                "type": "text",
                "text": "Table 1 (continued)",
                "page_idx": 3,
            },
            {
                "type": "table",
                "table_body": "| Header 1 | Header 2 |\n| --- | --- |\n| Data 3 | Data 4 |",
                "table_caption": ["续表"],
                "page_idx": 3,
            },
        ]

        merged = merge_continued_tables(content_list)
        assert len(merged) == 1
        table = merged[0]
        assert table["page_idx"] == 2
        assert table["page_idx_end"] == 3
        assert "Data 1" in table["table_body"]
        assert "Data 3" in table["table_body"]

    def test_substantive_text_between_tables_prevents_merge(self):
        content_list = [
            {
                "type": "table",
                "table_body": "| H1 | H2 |\n|---|---|\n| 1 | 2 |",
                "page_idx": 1,
            },
            {
                "type": "text",
                "text": "Section 2.3 discusses the overall methodology and performance evaluation.",
                "page_idx": 2,
            },
            {
                "type": "table",
                "table_body": "| H1 | H2 |\n|---|---|\n| 3 | 4 |",
                "page_idx": 2,
            },
        ]

        merged = merge_continued_tables(content_list)
        assert len(merged) == 3
        assert merged[0]["type"] == "table"
        assert merged[1]["type"] == "text"
        assert merged[2]["type"] == "table"

    def test_different_column_counts_prevent_merge(self):
        content_list = [
            {
                "type": "table",
                "table_body": "| Col1 | Col2 |\n|---|---|\n| 1 | 2 |",
                "page_idx": 0,
            },
            {
                "type": "table",
                "table_body": "| Col1 | Col2 | Col3 |\n|---|---|---|\n| 1 | 2 | 3 |",
                "page_idx": 1,
            },
        ]

        merged = merge_continued_tables(content_list)
        assert len(merged) == 2

    def test_non_consecutive_pages_prevent_merge(self):
        content_list = [
            {
                "type": "table",
                "table_body": "| Col1 | Col2 |\n|---|---|\n| 1 | 2 |",
                "page_idx": 1,
            },
            {
                "type": "table",
                "table_body": "| Col1 | Col2 |\n|---|---|\n| 3 | 4 |",
                "page_idx": 5,
            },
        ]

        merged = merge_continued_tables(content_list)
        assert len(merged) == 2

    def test_conflicting_caption_prevents_merge(self):
        content_list = [
            {
                "type": "table",
                "table_body": "| Col1 | Col2 |\n|---|---|\n| 1 | 2 |",
                "table_caption": ["Table 1: Training Parameters"],
                "page_idx": 1,
            },
            {
                "type": "table",
                "table_body": "| Col1 | Col2 |\n|---|---|\n| 3 | 4 |",
                "table_caption": ["Table 2: Benchmark Results"],
                "page_idx": 2,
            },
        ]

        merged = merge_continued_tables(content_list)
        assert len(merged) == 2

    def test_three_page_table_stitching(self):
        content_list = [
            {
                "type": "table",
                "table_body": "| Item | Price |\n| --- | --- |\n| A | 10 |",
                "page_idx": 1,
            },
            {
                "type": "table",
                "table_body": "| Item | Price |\n| --- | --- |\n| B | 20 |",
                "page_idx": 2,
                "table_caption": ["continued"],
            },
            {
                "type": "table",
                "table_body": "| Item | Price |\n| --- | --- |\n| C | 30 |",
                "page_idx": 3,
                "table_caption": ["continued"],
            },
        ]

        merged = merge_continued_tables(content_list)
        assert len(merged) == 1
        assert merged[0]["page_idx"] == 1
        assert merged[0]["page_idx_end"] == 3
        for item in ("A | 10", "B | 20", "C | 30"):
            assert item in merged[0]["table_body"]
        assert merged[0]["table_body"].count("Item | Price") == 1

    @pytest.mark.parametrize(
        "header, expected_pages",
        [
            # Same labels and width, but East and West cover different columns.
            ('<th colspan="2">East</th><th>West</th>', 1),
            # Custom attributes do not increase the actual width of the row.
            ('<th>East</th><th data-colspan="2">West</th>', 2),
        ],
    )
    def test_html_header_spans_determine_column_grouping(self, header, expected_pages):
        original = '<th>East</th><th colspan="2">West</th>'
        pages = [
            {
                "type": "table",
                "page_idx": 0,
                "table_body": f"<table><tr>{original}</tr></table>",
            },
            {
                "type": "table",
                "page_idx": 1,
                "table_caption": ["continued"],
                "table_body": f"<table><tr>{header}</tr></table>",
            },
        ]

        merged = merge_continued_tables(pages)
        assert len(merged) == expected_pages
        assert original in merged[0]["table_body"]
        assert header in merged[-1]["table_body"]

    def test_html_table_merging(self):
        table_html_1 = "<table><tbody><tr><th>Name</th><th>Score</th></tr><tr><td>Alice</td><td>90</td></tr></tbody></table>"
        table_html_2 = "<table><tbody><tr><th>Name</th><th>Score</th></tr><tr><td>Bob</td><td>95</td></tr></tbody></table>"

        content_list = [
            {"type": "table", "table_body": table_html_1, "page_idx": 4},
            {
                "type": "table",
                "table_body": table_html_2,
                "page_idx": 5,
                "table_caption": ["continued"],
            },
        ]

        merged = merge_continued_tables(content_list)
        assert len(merged) == 1
        assert merged[0]["page_idx"] == 4
        assert merged[0]["page_idx_end"] == 5
        body = merged[0]["table_body"]
        assert "Alice" in body
        assert "Bob" in body
        # Repeated header in second part should be stripped
        assert body.count("<th>Name</th>") == 1

    @pytest.mark.parametrize(
        "header, record",
        [
            ("", '<tr><th scope="row">Tea</th><td>42</td></tr>'),
            ("", "<tr><th scope=rowgroup>Tea</th><th>42</th></tr>"),
            (
                "<tr><th>Item</th><th>Qty</th></tr>",
                "<tr><th>Tea</th><td>42</td></tr>",
            ),
            (
                '<tr><td></td><th scope="col">Orders</th></tr>',
                '<tr><th scope="row">Tea</th><td>42</td></tr>',
            ),
            (
                "<tr><td></td><th scope=colgroup>Orders</th></tr>"
                "<tr><th>Item</th><th>Qty</th></tr>",
                "<tr><th>Tea</th><td>42</td></tr>",
            ),
            (
                "<thead><tr><td></td><th>Orders</th></tr>"
                "<tr><th>Item</th><th>Qty</th></tr></thead>",
                '<tr><th scope="row">Tea</th><td>42</td></tr>',
            ),
        ],
    )
    def test_html_keeps_repeated_records_with_row_headers(self, header, record):
        pages = [
            {
                "type": "table",
                "table_body": f"<table>{header}<tbody>{record}</tbody></table>",
                "page_idx": page,
                "table_caption": ["Table 1" if page == 0 else "Table 1 (continued)"],
            }
            for page in range(3)
        ]

        (merged,) = merge_continued_tables(pages)

        assert merged["page_idx_end"] == 2
        assert merged["table_body"].count(record) == 3
        for label in ("Item", "Orders"):
            assert merged["table_body"].count(label) == header.count(label)


class TestConfigMergeContinuedTables:
    """Test configuration field for merge_continued_tables."""

    def test_default_is_false(self):
        cfg = RAGAnythingConfig()
        assert cfg.merge_continued_tables is False

    def test_env_override(self, monkeypatch):
        monkeypatch.setenv("MERGE_CONTINUED_TABLES", "true")
        cfg = RAGAnythingConfig()
        assert cfg.merge_continued_tables is True


def test_same_page_or_unlabelled_tables_remain_separate():
    table = {
        "type": "table",
        "table_body": "| A | B |\n|---|---|\n|1|2|",
        "page_idx": 0,
    }
    assert (
        len(merge_continued_tables([table, {**table, "table_caption": ["continued"]}]))
        == 2
    )
    assert len(merge_continued_tables([table, {**table, "page_idx": 1}])) == 2


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("Table 1", "Table 2 (continued)"),
        ("Students who left school", "Students who continued their studies"),
        ("Table 1", "Table 1: Continued education by campus"),
        ("Students", "Continued-education enrollment"),
        ("表 1", "續表 2"),
        ("簡明綜合財務狀況表", "簡明綜合現金流量表（續）"),
        ("合并资产负债表", "合并现金流量表（续）"),
        ("表 1 资产负债表", "表 1 现金流量表 (续)"),
        ("表 1", "表 1 持續經營"),
        ("表 1", "表 1 续约成本"),
        ("表 1", "表 1 业务存续"),
        ("_Table 1_", "Table 2 (continued)"),
        ("Table 1", "_Table 2 (continued)_"),
        ("附Table 1", "附Table 2 (continued)"),
    ],
)
def test_conflicting_or_unmarked_caption_does_not_continue_table(first, second):
    table = {
        "type": "table",
        "table_body": "| A | B |\n|---|---|\n|1|2|",
        "page_idx": 0,
        "table_caption": [first],
    }
    other = {**table, "page_idx": 1, "table_caption": [second]}
    assert len(merge_continued_tables([table, other])) == 2


@pytest.mark.parametrize(
    ("caption", "label", "next_caption"),
    [
        ("Table 1", "Table 2 (continued)", ""),
        ("Table 1", "Table 2 (cont.)", "Table 1 (continued)"),
        ("表 1", "表 2（续）", "续表"),
        ("簡明綜合財務狀況表", "簡明綜合現金流量表（續）", ""),
        ("合并资产负债表", "合并现金流量表（续）", ""),
        ("Table 1a", "Table 1b (continued)", ""),
        ("Table 2.1", "Table 2.2 (continued)", ""),
    ],
)
def test_conflicting_continuation_text_preserves_both_tables(
    caption, label, next_caption
):
    first = {
        "type": "table",
        "table_body": "| A | B |\n|---|---|\n|1|2|",
        "page_idx": 0,
        "table_caption": [caption],
    }
    marker = {"type": "text", "text": label, "page_idx": 1}
    second = {
        "type": "table",
        "table_body": "| A | B |\n|---|---|\n|3|4|",
        "page_idx": 1,
    }
    if next_caption:
        second["table_caption"] = [next_caption]
    blocks = [first, marker, second]
    assert merge_continued_tables(blocks) == blocks


@pytest.mark.parametrize("window", [0, 1])
def test_page_context_covers_the_whole_merged_table(window):
    from raganything.modalprocessors import ContextConfig, ContextExtractor

    first = {"type": "table", "page_idx": 1, "table_body": "| A |\n|---|\n| 1 |"}
    last = {**first, "page_idx": 2, "table_caption": ["Continued"]}
    (table,) = merge_continued_tables([first, last])
    blocks = [
        {"type": "text", "page_idx": 0, "text": "Before"},
        {"type": "text", "page_idx": 1, "text": "Revenue"},
        table,
        {"type": "text", "page_idx": 2, "text": "Amounts in millions"},
        {"type": "text", "page_idx": 3, "text": "After"},
        {"type": "text", "page_idx": 4, "text": "Unrelated"},
    ]
    extractor = ContextExtractor(ContextConfig(context_window=window))
    context = extractor.extract_context(blocks, table, content_format="minerU")
    expected = ["Revenue", "[Page 3] Amounts in millions"]
    if window:
        expected = ["[Page 1] Before", *expected, "[Page 4] After"]
    assert context.splitlines() == expected


@pytest.mark.parametrize("end_page", [None, 0, "2"])
def test_missing_or_invalid_end_page_keeps_single_page_context(end_page):
    from raganything.modalprocessors import ContextConfig, ContextExtractor

    extractor = ContextExtractor(ContextConfig(context_window=0))
    blocks = [
        {"type": "text", "page_idx": 1, "text": "Here"},
        {"type": "text", "page_idx": 2, "text": "Next"},
    ]
    item = {"page_idx": 1, "page_idx_end": end_page}
    assert extractor.extract_context(blocks, item, content_format="minerU") == "Here"


def test_content_between_tables_survives_page_mapping():
    from raganything.utils import separate_content_with_page_map

    first = {"type": "table", "page_idx": 0, "table_body": "| A |\n|---|\n| 1 |"}
    second = {**first, "page_idx": 1, "table_caption": ["Continued"]}
    note = "Q3 costs rose by 12%."
    middle = {"type": "text", "page_idx": 1, "content": note}
    blocks = merge_continued_tables([first, middle, second])
    text, tables, pages = separate_content_with_page_map(blocks)
    assert text == note
    assert pages == [(0, len(note), 1)]
    assert len(tables) == 2


@pytest.mark.parametrize(
    "middle",
    [
        {"text": " ", "content": "Table 2 (continued)"},
        {"content": "Demand continued to fall in Q3."},
        {"text": "Demand continued to fall in Q3."},
        {"text": "A note", "content": "Table 1 (continued)"},
        {"img_path": "figure.png"},
    ],
)
def test_substantive_or_conflicting_block_prevents_merge(middle):
    first = {
        "type": "table",
        "page_idx": 0,
        "table_body": "| A |\n|---|\n| 1 |",
        "table_caption": ["Table 1"],
    }
    second = {**first, "page_idx": 1, "table_caption": ["Continued"]}
    blocks = [first, {"type": "text", **middle}, second]
    assert merge_continued_tables(blocks) == blocks


@pytest.mark.parametrize("field", ["text", "content"])
@pytest.mark.parametrize("note", ["表1显示需求持续下降。", "The cont. value is 3."])
def test_prose_cannot_supply_a_continuation_marker(field, note):
    first = {"type": "table", "page_idx": 0, "table_body": "| A |\n|---|\n| 1 |"}
    second = {**first, "page_idx": 1}
    blocks = [first, {"type": "text", field: note}, second]
    assert merge_continued_tables(blocks) == blocks


@pytest.mark.parametrize("field", ["text", "content"])
@pytest.mark.parametrize(
    "label",
    [
        "Table 1 (continued)",
        "Continued from previous page",
        "Table 1: Continued",
        "Table 1 — continued",
        "Table 1 (continued).",
        "_Table 1 (continued)_",
        "表 1（续）",
    ],
)
def test_standalone_continuation_label(field, label):
    first = {"type": "table", "page_idx": 0, "table_body": "| A |\n|---|\n| 1 |"}
    second = {**first, "page_idx": 1, "table_body": "| A |\n|---|\n| 2 |"}
    marker = {"type": "text", "page_idx": 1, field: label}
    (merged,) = merge_continued_tables([first, marker, second])
    assert merged["page_idx_end"] == 1
    assert "| 2 |" in merged["table_body"]


@pytest.mark.parametrize(
    ("first_marker", "next_marker"),
    [
        ("表 1 续", "表 1续"),
        ("表 1（续）", "表 1（续表）"),
        ("表 1 续上页", "表 1（续上表）"),
        ("表 1（续1）", "表 1（续2）"),
        ("表 1（续一）", "表 1（续二）"),
        ("表 1（续页1）", "表 1（续页2）"),
        ("表 1 手续费及佣金续表", "表 1 手续费及佣金续表二"),
        ("表 1 手续费及佣金续页1", "表 1 手续费及佣金续页2"),
        ("表 1（续表一）", "表 1（续第 2 页）"),
    ],
)
def test_word_in_caption_keeps_its_own_continuations(first_marker, next_marker):
    def table(page, caption, row):
        return {
            "type": "table",
            "page_idx": page,
            "table_caption": [caption],
            "table_body": f"| Item | USD |\n|---|---|\n{row}",
        }

    balance = table(0, "合并资产负债表", "| Cash | 90 |")
    fees = table(1, "表 1 手续费及佣金", "| Fees | 15 |")
    more = table(2, first_marker, "| Commission | 25 |")
    total = table(3, next_marker, "| Total | 40 |")

    first, second = merge_continued_tables([balance, fees, more, total])

    assert first == balance
    assert (second["page_idx"], second["page_idx_end"]) == (1, 3)
    assert second["table_caption"] == fees["table_caption"]
    assert second["table_body"] == (
        fees["table_body"] + "\n| Commission | 25 |\n| Total | 40 |"
    )


@pytest.mark.parametrize("caption", ["表1长期支出明细续表", "表1支出明细续页数量"])
def test_attached_continuation_requires_the_same_title_and_a_complete_marker(caption):
    pages = [
        {
            "type": "table",
            "page_idx": i,
            "table_caption": [title],
            "table_body": f"| Item | USD |\n|---|---|\n| Cost | {i} |",
        }
        for i, title in enumerate(["表1支出明细", caption])
    ]

    assert merge_continued_tables(pages) == pages


def test_consumed_label_constrains_only_its_own_table():
    def table(page):
        return {
            "type": "table",
            "table_body": f"| A | B |\n|---|---|\n|{page}|2|",
            "page_idx": page,
        }

    def label(number, page):
        return {"type": "text", "text": f"Table {number} (continued)", "page_idx": page}

    conflict = label(2, 2)
    blocks = [
        table(0),
        label(1, 1),
        table(1),
        conflict,
        table(2),
        label(2, 3),
        table(3),
    ]
    first, marker, second = merge_continued_tables(blocks)
    assert (first["page_idx"], first["page_idx_end"]) == (0, 1)
    assert marker == conflict
    assert (second["page_idx"], second["page_idx_end"]) == (2, 3)


@pytest.mark.parametrize(
    ("caption", "continued_caption"),
    [
        ("Table 1", "Table 1 (cont.)"),
        ("Table 1", "Table 1 cont."),
        ("Table 1", "Table 1 (continued): Details by campus"),
        ("Table 1", "Table 1 Continued from previous page"),
        ("Table 1", "Continued on next page"),
        ("Table 1", "Continued from p. 2"),
        ("Table 1", "Continued from preceding page"),
        ("Table 1", "Table 1. Continued (page 2 of 3)"),
        ("Table 1", "Table 1 (continued, page 2 of 3)"),
        ("Revenue by segment", "Revenue by segment (Cont.)"),
        ("合并资产负债表", "合并资产负债表（续）"),
        ("表 2.1 资产明细", "表 2.1（续）"),
        ("合并资产负债表", "（续）"),
        ("簡明綜合財務狀況表", "簡明綜合財務狀況表（續）"),
        ("表 1", "表 1 (續)"),
        ("表 1", "續表 1"),
        ("表 1", "（續）"),
    ],
)
def test_abbreviated_and_full_width_continuation_captions_merge(
    caption, continued_caption
):
    first = {
        "type": "table",
        "table_body": "| A | B |\n|---|---|\n|1|2|",
        "page_idx": 0,
        "table_caption": [caption],
    }
    second = {
        **first,
        "table_body": "| A | B |\n|---|---|\n|3|4|",
        "page_idx": 1,
        "table_caption": [continued_caption],
    }
    (merged,) = merge_continued_tables([first, second])
    assert merged["page_idx_end"] == 1
    assert "|3|4|" in merged["table_body"]
    assert merged["table_caption"] == [caption]


@pytest.mark.parametrize("caption", ["Contents", "Contract terms", "Discont. items"])
def test_words_starting_with_cont_do_not_mark_continuation(caption):
    first = {
        "type": "table",
        "table_body": "| A | B |\n|---|---|\n|1|2|",
        "page_idx": 0,
    }
    second = {**first, "page_idx": 1, "table_caption": [caption]}
    assert len(merge_continued_tables([first, second])) == 2


def test_merged_table_keeps_both_page_images_in_stored_chunk():
    from raganything.processor import ProcessorMixin

    first = {
        "type": "table",
        "table_body": "| A | B |\n|---|---|\n|1|2|",
        "page_idx": 0,
        "img_path": "/output/page1.png",
    }
    second = {
        **first,
        "page_idx": 1,
        "table_caption": ["continued"],
        "img_path": "/output/page2.png",
    }
    (merged,) = merge_continued_tables([first, second])
    assert merged["table_img_paths"] == ["/output/page1.png", "/output/page2.png"]
    chunk = ProcessorMixin()._apply_chunk_template("table", merged, "Combined table")
    assert "Image Path: /output/page1.png" in chunk
    assert "Table Image Path: /output/page2.png" in chunk
    assert "table_img_paths" not in first
