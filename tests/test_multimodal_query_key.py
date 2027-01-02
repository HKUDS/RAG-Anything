"""Tests for multimodal query cache key generation."""

import logging
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from raganything.query import QueryMixin


def _cache_key(file_path: str | Path) -> str:
    return QueryMixin()._generate_multimodal_cache_key(
        "describe this image",
        [{"type": "image", "img_path": file_path}],
        "mix",
    )


def _query_options_key(**kwargs) -> str:
    return QueryMixin()._generate_multimodal_cache_key(
        "summarize this table",
        [{"type": "table", "table_data": "name,value\nalpha,1"}],
        "mix",
        **kwargs,
    )


def test_cache_key_distinguishes_same_named_files_with_different_content(tmp_path):
    first = tmp_path / "first" / "diagram.png"
    second = tmp_path / "second" / "diagram.png"
    first.parent.mkdir()
    second.parent.mkdir()
    first.write_bytes(b"first image")
    second.write_bytes(b"second image")

    assert _cache_key(str(first)) != _cache_key(str(second))


@pytest.mark.parametrize("exists", [True, False])
def test_cache_key_matches_string_and_path_inputs(tmp_path, exists):
    image = tmp_path / "diagram.png"
    if exists:
        image.write_bytes(b"image")

    assert _cache_key(image) == _cache_key(str(image))


def test_cache_key_changes_when_file_content_changes(tmp_path):
    image = tmp_path / "diagram.png"
    image.write_bytes(b"original image")
    original_key = _cache_key(str(image))

    image.write_bytes(b"updated image")

    assert _cache_key(str(image)) != original_key


def test_cache_key_distinguishes_unavailable_paths_with_same_name(tmp_path):
    first = tmp_path / "first" / "missing.png"
    second = tmp_path / "second" / "missing.png"

    assert _cache_key(str(first)) != _cache_key(str(second))


@pytest.mark.parametrize(
    ("first_options", "second_options"),
    [
        ({"only_need_context": False}, {"only_need_context": True}),
        ({"only_need_prompt": False}, {"only_need_prompt": True}),
        ({"chunk_top_k": 10}, {"chunk_top_k": 20}),
        (
            {"conversation_history": [{"role": "user", "content": "first"}]},
            {"conversation_history": [{"role": "user", "content": "second"}]},
        ),
        ({"user_prompt": "be concise"}, {"user_prompt": "be detailed"}),
        ({"enable_rerank": False}, {"enable_rerank": True}),
        ({"include_references": False}, {"include_references": True}),
    ],
)
def test_cache_key_distinguishes_result_affecting_query_options(
    first_options, second_options
):
    assert _query_options_key(**first_options) != _query_options_key(**second_options)


def test_cache_key_distinguishes_model_functions():
    def first_model():
        return None

    def second_model():
        return None

    first_key = _query_options_key(model_func=first_model)

    assert first_key == _query_options_key(model_func=first_model)
    assert first_key != _query_options_key(model_func=second_model)


class _MemoryCache:
    def __init__(self):
        self.global_config = {"enable_llm_cache": True}
        self.entries = {}

    async def get_by_id(self, cache_key):
        return self.entries.get(cache_key)

    async def upsert(self, entries):
        self.entries.update(entries)

    async def index_done_callback(self):
        return None


class _QueryHarness(QueryMixin):
    def __init__(self):
        self.logger = logging.getLogger("test.multimodal_query_key")
        self.lightrag = SimpleNamespace(llm_response_cache=_MemoryCache())
        self.only_context_calls = []

    async def _ensure_lightrag_initialized(self):
        return {"success": True}

    async def _process_multimodal_query_content(self, query, multimodal_content):
        return f"enhanced: {query}", True

    async def aquery(self, query, mode="mix", system_prompt=None, **kwargs):
        only_need_context = kwargs.get("only_need_context", False)
        self.only_context_calls.append(only_need_context)
        return "retrieved context" if only_need_context else "generated answer"


@pytest.mark.asyncio
async def test_context_only_cache_entry_is_not_reused_as_a_generated_answer():
    harness = _QueryHarness()
    content = [{"type": "table", "table_data": "name,value\nalpha,1"}]

    context = await harness.aquery_with_multimodal(
        "summarize this table",
        content,
        only_need_context=True,
    )
    answer = await harness.aquery_with_multimodal(
        "summarize this table",
        content,
        only_need_context=False,
    )

    assert context == "retrieved context"
    assert answer == "generated answer"
    assert harness.only_context_calls == [True, False]


@pytest.fixture
def caption_query():
    query = QueryMixin()
    query.logger = logging.getLogger(__name__)
    query._ensure_lightrag_initialized = AsyncMock(return_value={"success": True})
    caption = AsyncMock(return_value="The city is Oslo")
    query.modal_processors = {"table": SimpleNamespace(modal_caption_func=caption)}

    async def answer(prompt, **kwargs):
        if "The city is Oslo" in prompt:
            return "Oslo"
        return "Uncertain"

    query.lightrag = SimpleNamespace(aquery=answer, llm_response_cache=_MemoryCache())
    return query, caption


def test_rendered_chart_cache_tracks_only_the_image_processor(tmp_path):
    chart = tmp_path / "chart.png"
    chart.write_bytes(b"chart")
    content = [{"type": "chart", "img_path": chart}]
    query = QueryMixin()
    query.modal_processors = {"generic": object()}

    def key():
        return query._generate_multimodal_cache_key("Describe", content, "mix")

    fallback = key()
    query.modal_processors["table"] = object()
    assert key() == fallback
    query.modal_processors["image"] = object()
    assert key() != fallback


@pytest.mark.asyncio
@pytest.mark.parametrize("only_need_context", [False, True])
@pytest.mark.parametrize("enabled_first", [False, True])
async def test_cache_separates_table_processing_from_raw_fallback(
    caption_query, only_need_context, enabled_first
):
    query, caption = caption_query
    table = query.modal_processors["table"]
    content = [{"type": "table", "table_body": "city,population\nOslo,700000"}]

    for enabled in (enabled_first, not enabled_first, enabled_first):
        query.modal_processors = {"table": table} if enabled else {}
        result = await query.aquery_with_multimodal(
            "Which city?", content, only_need_context=only_need_context
        )
        assert result == ("Oslo" if enabled else "Uncertain")

    caption.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("only_need_context", [False, True])
async def test_multimodal_cache_tracks_query_templates(
    caption_query, only_need_context
):
    query, caption = caption_query
    content = [{"type": "table", "table_body": "city,population\nOslo,700000"}]
    query._instance_prompts = dict(query._prompt_templates.items())
    query._instance_prompts["QUERY_TABLE_ANALYSIS"] = (
        "Report the population: {table_data}"
    )

    def describe(prompt, **kwargs):
        if prompt.startswith("Identify the city:"):
            return "The city is Oslo"
        return "Population: 700000"

    caption.side_effect = describe

    async def ask():
        return await query.aquery_with_multimodal(
            "Which city?", content, only_need_context=only_need_context
        )

    assert await ask() == "Uncertain"
    query._instance_prompts["QUERY_TABLE_ANALYSIS"] = "Identify the city: {table_data}"
    assert await ask() == "Oslo"
    query._instance_prompts["vision_prompt"] = "Unrelated ingestion change"
    assert await ask() == "Oslo"
    assert caption.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure", [RuntimeError("temporarily unavailable"), None, "", "  \n"]
)
async def test_multimodal_answer_is_cached_after_caption_recovers(
    caption_query, failure
):
    query, caption = caption_query
    caption.side_effect = [failure, "The city is Oslo"]
    content = [{"type": "table", "table_body": "city,population\nOslo,700000"}]

    assert await query.aquery_with_multimodal("Which city?", content) == "Uncertain"
    assert await query.aquery_with_multimodal("Which city?", content) == "Oslo"
    assert await query.aquery_with_multimodal("Which city?", content) == "Oslo"
    assert caption.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fields,old_key",
    [
        ({}, "fa5a8841cd829bbd57e8522c1522ec11"),
        (
            {"table_footnote": "Population in people"},
            "a918de8f4377c1202659d3a885d78d69",
        ),
    ],
)
async def test_multimodal_query_ignores_answers_from_incomplete_descriptions(
    caption_query, fields, old_key
):
    query, caption = caption_query
    content = [
        {"type": "table", "table_body": "city,population\nOslo,700000", **fields}
    ]
    # Persisted keys before caption retry handling and table footnote support.
    await query.lightrag.llm_response_cache.upsert(
        {f"multimodal_query:{old_key}": {"return": "Uncertain"}}
    )

    assert await query.aquery_with_multimodal("Which city?", content) == "Oslo"
    assert await query.aquery_with_multimodal("Which city?", content) == "Oslo"
    caption.assert_awaited_once()


@pytest.mark.asyncio
async def test_equation_query_ignores_answer_cached_without_description(caption_query):
    query, caption = caption_query
    query.modal_processors["equation"] = SimpleNamespace(modal_caption_func=caption)
    content = [
        {"type": "equation", "latex": "P/A", "text": "Population density of Oslo"}
    ]
    # Persisted when only P/A reached the caption provider.
    old_key = "multimodal_query:f70dc7932f74f6da9fb6d3b3d3dcddb5"
    await query.lightrag.llm_response_cache.upsert({old_key: {"return": "Uncertain"}})

    assert await query.aquery_with_multimodal("Which city?", content) == "Oslo"
    assert await query.aquery_with_multimodal("Which city?", content) == "Oslo"
    caption.assert_awaited_once()
    assert "Population density of Oslo" in caption.await_args.args[0]


@pytest.mark.asyncio
async def test_multimodal_retrieval_ignores_old_context_and_propagates_errors(
    caption_query,
):
    query, caption = caption_query
    content = [{"type": "table", "table_body": "city,population\nOslo,700000"}]
    key = query._generate_multimodal_cache_key(
        "Which city?", content, "mix", system_prompt=None, only_need_context=True
    )
    await query.lightrag.llm_response_cache.upsert({key: {"return": "old context"}})
    retrieve = AsyncMock(side_effect=["fresh context", RuntimeError("index offline")])
    query.lightrag.aquery = retrieve

    result = await query.aquery_with_multimodal(
        "Which city?", content, only_need_context=True
    )
    assert result == "fresh context"
    with pytest.raises(RuntimeError, match="index offline"):
        await query.aquery_with_multimodal(
            "Which city?", content, only_need_context=True
        )
    assert retrieve.await_count == 2
    assert "The city is Oslo" in retrieve.await_args.args[0]
    caption.assert_awaited_once()
