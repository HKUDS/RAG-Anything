import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from test_multimodal_kg_real_stores import (  # noqa: F401
    TABLE,
    close_frontdoor,
    frontdoor_rag,
)

from raganything.modalprocessors import (
    EquationModalProcessor,
    GenericModalProcessor,
    ImageModalProcessor,
    TableModalProcessor,
)

PARSERS = [
    pytest.param(ImageModalProcessor, "_parse_response", id="image"),
    pytest.param(TableModalProcessor, "_parse_table_response", id="table"),
    pytest.param(EquationModalProcessor, "_parse_equation_response", id="equation"),
    pytest.param(GenericModalProcessor, "_parse_generic_response", id="generic"),
]


def reply(field=None, value=None):
    """A valid JSON caption reply with one field replaced."""
    info = {"entity_name": "Refunds", "entity_type": "table", "summary": "By month"}
    data = {"detailed_description": "Refunds fell in May.", "entity_info": info}
    if field:
        (data if field in data else info)[field] = value
    return json.dumps(data)


def parse(cls, method, response):
    description, entity = getattr(cls.__new__(cls), method)(response)
    return {"detailed_description": description, **entity}


@pytest.mark.parametrize(("cls", "method"), PARSERS)
@pytest.mark.parametrize(
    "field", ["detailed_description", "entity_name", "entity_type", "summary"]
)
@pytest.mark.parametrize(
    ("value", "texts"),
    [
        (["alpha", "beta"], ["alpha", "beta"]),
        ({"first": "alpha", "second": ["beta"]}, ["alpha", "beta"]),
        (2025, ["2025"]),
    ],
    ids=["list", "object", "number"],
)
def test_non_string_fields_become_text(cls, method, field, value, texts):
    result = parse(cls, method, reply(field, value))

    assert all(isinstance(text, str) for text in result.values()), result
    assert all(text in result[field] for text in texts)
    assert "['" not in result[field]
    if field != "detailed_description":
        assert result["detailed_description"] == "Refunds fell in May."


@pytest.mark.parametrize(("cls", "method"), PARSERS)
@pytest.mark.parametrize(
    "field", ["detailed_description", "entity_name", "entity_type", "summary"]
)
def test_zero_is_a_value_not_a_missing_caption_field(cls, method, field):
    result = parse(cls, method, reply(field, 0))
    assert result[field] == ("0 (table)" if field == "entity_name" else "0")


@pytest.mark.parametrize(("cls", "method"), PARSERS)
@pytest.mark.parametrize("value", [None, [], " ", False])
def test_blank_name_or_type_keeps_the_description(cls, method, value):
    unnamed = parse(cls, method, reply("entity_name", value))
    assert unnamed["entity_name"].startswith("entity_")
    assert unnamed["entity_type"] == "table"

    untyped = parse(cls, method, reply("entity_type", value))
    assert untyped["entity_name"] == "Refunds (unknown)"
    assert untyped["entity_type"] == "unknown"

    for result in (unnamed, untyped):
        assert result["detailed_description"] == "Refunds fell in May."


@pytest.mark.parametrize(("cls", "method"), PARSERS)
def test_string_fields_are_unchanged(cls, method):
    assert parse(cls, method, reply()) == {
        "detailed_description": "Refunds fell in May.",
        "entity_name": "Refunds (table)",
        "entity_type": "table",
        "summary": "By month",
    }


@pytest.mark.parametrize(("cls", "method"), PARSERS)
def test_null_summary_uses_the_description(cls, method):
    result = parse(cls, method, reply("summary", None))
    assert result["summary"] == result["detailed_description"] == "Refunds fell in May."


async def insert_table(rag, doc_id, response):
    await rag._ensure_lightrag_initialized()
    rag.modal_processors["table"].modal_caption_func = AsyncMock(return_value=response)
    await rag.insert_content_list([TABLE], file_path=f"{doc_id}.pdf", doc_id=doc_id)


@pytest.mark.asyncio
async def test_null_entity_type_keeps_the_saved_graph(frontdoor_rag):  # noqa: F811
    rag = frontdoor_rag
    try:
        await insert_table(rag, "doc-first", reply())
        (graph,) = Path(rag.config.working_dir).rglob("*.graphml")
        assert "Refunds (table)" in graph.read_text(encoding="utf-8")

        await insert_table(rag, "doc-second", reply("entity_type", None))
        saved = graph.read_text(encoding="utf-8")
        assert saved, "the graph file was truncated"
        assert "Refunds (table)" in saved
    finally:
        await close_frontdoor(rag)


@pytest.mark.asyncio
async def test_list_summary_does_not_fail_the_document(frontdoor_rag):  # noqa: F811
    rag = frontdoor_rag
    try:
        await insert_table(rag, "doc-list", reply("summary", ["By month", "In euros"]))
        assert await rag.is_document_fully_processed("doc-list")
    finally:
        await close_frontdoor(rag)
