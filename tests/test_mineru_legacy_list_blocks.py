"""Legacy MinerU list/index blocks keep their text (list_items, no ``text``)."""

import json

from raganything.modalprocessors import ContextConfig, ContextExtractor
from raganything.parser import MineruParser
from raganything.utils import (
    extract_block_text,
    separate_content,
    separate_content_with_page_map,
)


def _legacy_content_list():
    # Shapes written by MinerU 3.x ``*_content_list.json`` (vlm/office backends
    # for lists and indexes, pipeline backend for reference lists).
    return [
        {"type": "text", "text": "Safety", "text_level": 1, "page_idx": 0},
        {
            "type": "list",
            "sub_type": "text",
            "list_items": ["1. Wear goggles.", "2. Disconnect power first."],
            "page_idx": 0,
        },
        {
            "type": "image",
            "img_path": "/abs/figure.png",
            "image_caption": ["Figure 1"],
            "page_idx": 0,
        },
        {
            "type": "index",
            "list_items": ["Introduction ..... 1", "Methods ..... 4"],
            "page_idx": 1,
        },
        {
            "type": "list",
            "sub_type": "ref_text",
            "list_items": ["[1] Smith, J. Lab Safety. 2020."],
            "page_idx": 1,
        },
    ]


def test_extract_block_text_reads_list_items():
    assert extract_block_text({"type": "list", "list_items": ["a", " ", "b"]}) == "a\nb"
    # v2-style span items are accepted as well.
    assert (
        extract_block_text(
            {"type": "list", "list_items": [{"type": "text", "content": "item"}]}
        )
        == "item"
    )
    # An explicit text field still wins.
    assert (
        extract_block_text({"type": "list", "text": "joined", "list_items": ["x"]})
        == "joined"
    )


def test_separate_content_keeps_legacy_list_and_index_text():
    text, multimodal_items = separate_content(_legacy_content_list())

    for expected in (
        "1. Wear goggles.",
        "2. Disconnect power first.",
        "Methods ..... 4",
        "[1] Smith, J. Lab Safety. 2020.",
    ):
        assert expected in text
    assert [item["type"] for item in multimodal_items] == ["image"]
    assert "Wear goggles" in multimodal_items[0]["_neighbor_text"]


def test_list_blocks_get_page_provenance():
    text, _, intervals = separate_content_with_page_map(_legacy_content_list())

    pages = {text[start:end]: page for start, end, page in intervals}
    assert pages["1. Wear goggles.\n2. Disconnect power first."] == 0
    assert pages["[1] Smith, J. Lab Safety. 2020."] == 1


def test_page_context_includes_legacy_list_text():
    extractor = ContextExtractor(ContextConfig(context_mode="page"))

    context = extractor.extract_context(
        _legacy_content_list(), {"page_idx": 0, "index": 2}, "minerU"
    )

    assert "# Safety" in context
    assert "Wear goggles" in context
    assert "Methods ..... 4" in context


def test_chunk_context_includes_legacy_list_text():
    extractor = ContextExtractor(ContextConfig(context_mode="chunk"))

    context = extractor.extract_context(
        _legacy_content_list(), {"page_idx": 0, "index": 2}, "minerU"
    )

    assert "Wear goggles" in context
    assert "Introduction ..... 1" in context


def test_list_blocks_respect_content_type_filter():
    extractor = ContextExtractor(
        ContextConfig(context_mode="page", filter_content_types=["image"])
    )

    context = extractor.extract_context(
        _legacy_content_list(), {"page_idx": 0, "index": 2}, "minerU"
    )

    assert "Wear goggles" not in context


def test_legacy_mineru_output_list_items_reach_document_text(tmp_path):
    parse_dir = tmp_path / "paper" / "auto"
    parse_dir.mkdir(parents=True)
    (parse_dir / "paper_content_list.json").write_text(
        json.dumps(
            [
                {"type": "text", "text": "Steps", "page_idx": 0},
                {
                    "type": "list",
                    "sub_type": "text",
                    "list_items": ["Open the valve.", "Read the gauge."],
                    "page_idx": 0,
                },
            ]
        ),
        encoding="utf-8",
    )

    content_list, _ = MineruParser._read_output_files(tmp_path, "paper")
    text, _ = separate_content(content_list)

    assert text == "Steps\n\nOpen the valve.\nRead the gauge."
