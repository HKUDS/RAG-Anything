"""Query callbacks and metrics must cover VLM-enhanced and multimodal query paths."""

from __future__ import annotations

import asyncio
import base64
import logging
from types import SimpleNamespace
from typing import Any

import pytest
from lightrag import QueryParam

from raganything.callbacks import (
    CallbackManager,
    MetricsCallback,
    ProcessingCallback,
)
from raganything.query import QueryMixin

_TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8"
    "/x8AAwMCAO+jRZkAAAAASUVORK5CYII="
)


class _RecordingQueryCallback(ProcessingCallback):
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def on_query_start(self, query: str, mode: str = "", **kwargs: Any) -> None:
        self.events.append(("on_query_start", {"query": query, "mode": mode, **kwargs}))

    def on_query_complete(
        self,
        query: str,
        mode: str = "",
        duration_seconds: float = 0.0,
        result_length: int = 0,
        **kwargs: Any,
    ) -> None:
        self.events.append(
            (
                "on_query_complete",
                {
                    "query": query,
                    "mode": mode,
                    "duration_seconds": duration_seconds,
                    "result_length": result_length,
                    **kwargs,
                },
            )
        )

    def on_query_error(
        self,
        query: str,
        mode: str = "",
        error: BaseException | str = "",
        **kwargs: Any,
    ) -> None:
        self.events.append(
            (
                "on_query_error",
                {"query": query, "mode": mode, "error": error, **kwargs},
            )
        )


class _MemoryCache:
    def __init__(self) -> None:
        self.global_config = {"enable_llm_cache": True}
        self.entries: dict[str, Any] = {}

    async def get_by_id(self, cache_key: str) -> Any:
        return self.entries.get(cache_key)

    async def upsert(self, entries: dict[str, Any]) -> None:
        self.entries.update(entries)

    async def index_done_callback(self) -> None:
        return None


class _CallbackQueryHarness(QueryMixin):
    def __init__(self, image_path) -> None:
        self.logger = logging.getLogger(__name__)
        self.config = SimpleNamespace(
            working_dir=str(image_path.parent),
            parser_output_dir=str(image_path.parent),
        )
        self.context = f"Retrieved context\nImage Path: {image_path}"
        self.prompt = f"Answer using this context:\n{self.context}"
        self.retrieval_error: Exception | None = None
        self.vision_error: Exception | None = None
        self.caption_error: Exception | None = None
        self.cache = _MemoryCache()
        self.lightrag = SimpleNamespace(
            aquery=self._retrieve,
            llm_response_cache=self.cache,
        )
        self.vision_model_func = self._vision
        self.callback_manager = CallbackManager()

    async def _ensure_lightrag_initialized(self) -> dict[str, Any]:
        return {"success": True}

    async def _retrieve(
        self, query: str, param: QueryParam, system_prompt: str | None = None
    ):
        await asyncio.sleep(0)
        if self.retrieval_error is not None:
            raise self.retrieval_error
        if param.mode == "bypass":
            return "bypass answer"
        if param.only_need_prompt:
            return self.prompt
        if param.only_need_context:
            return self.context
        return "text fallback answer"

    async def _vision(self, prompt: str, **kwargs: Any):
        await asyncio.sleep(0)
        if self.vision_error is not None:
            raise self.vision_error
        if kwargs.get("stream"):
            return self._stream("vision", " answer")
        return "vision answer"

    async def _process_multimodal_query_content(
        self, base_query: str, multimodal_content: list[dict[str, Any]]
    ) -> tuple[str, bool]:
        await asyncio.sleep(0)
        if self.caption_error is not None:
            raise self.caption_error
        return (
            f"User query: {base_query}\n\nRelated multimodal content description:\ntable summary",
            True,
        )

    @staticmethod
    async def _stream(*chunks: str):
        for chunk in chunks:
            yield chunk


@pytest.fixture
def harness(tmp_path):
    image_path = tmp_path / "figure.png"
    image_path.write_bytes(_TINY_PNG)
    instance = _CallbackQueryHarness(image_path)
    recorder = _RecordingQueryCallback()
    metrics = MetricsCallback()
    instance.callback_manager.register(recorder)
    instance.callback_manager.register(metrics)
    return instance, recorder, metrics


@pytest.mark.asyncio
@pytest.mark.parametrize("entrypoint", ["aquery", "aquery_vlm_enhanced"])
@pytest.mark.parametrize("return_multimodal_context", [False, True])
async def test_vlm_query_emits_start_and_complete_callbacks(
    harness, entrypoint, return_multimodal_context
):
    instance, recorder, metrics = harness

    result = await getattr(instance, entrypoint)(
        "Describe the figure",
        mode="mix",
        return_multimodal_context=return_multimodal_context,
    )

    if return_multimodal_context:
        assert result["response"] == "vision answer"
    else:
        assert result == "vision answer"

    assert [name for name, _ in recorder.events] == [
        "on_query_start",
        "on_query_complete",
    ]
    assert recorder.events[0][1] == {"query": "Describe the figure", "mode": "mix"}
    complete_payload = recorder.events[1][1]
    assert complete_payload["query"] == "Describe the figure"
    assert complete_payload["mode"] == "mix"
    assert complete_payload["result_length"] == len("vision answer")
    assert complete_payload["duration_seconds"] >= 0.0
    assert metrics.metrics["queries_executed"] == 1
    assert metrics.metrics["errors"] == []


@pytest.mark.asyncio
@pytest.mark.parametrize("entrypoint", ["aquery", "aquery_vlm_enhanced"])
@pytest.mark.parametrize(
    ("scenario", "mode", "kwargs", "expected_text"),
    [
        ("no_images_fallback", "hybrid", {}, "text fallback answer"),
        ("bypass", "bypass", {}, "bypass answer"),
        ("only_need_context", "local", {"only_need_context": True}, None),
    ],
)
async def test_vlm_query_fallback_and_bypass_emit_callbacks(
    harness, entrypoint, scenario, mode, kwargs, expected_text
):
    instance, recorder, metrics = harness
    if scenario == "no_images_fallback":
        instance.prompt = "Prompt with no image references"

    result = await getattr(instance, entrypoint)("Check context", mode=mode, **kwargs)

    expected = instance.context if expected_text is None else expected_text
    assert result == expected
    assert [name for name, _ in recorder.events] == [
        "on_query_start",
        "on_query_complete",
    ]
    assert recorder.events[0][1] == {"query": "Check context", "mode": mode}
    assert recorder.events[1][1]["result_length"] == len(expected)
    assert metrics.metrics["queries_executed"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("entrypoint", ["aquery", "aquery_vlm_enhanced"])
@pytest.mark.parametrize("failure_stage", ["retrieval", "vision"])
async def test_vlm_query_dispatches_error_callback_on_failure(
    harness, entrypoint, failure_stage
):
    instance, recorder, metrics = harness
    boom = RuntimeError(f"{failure_stage} failed")
    if failure_stage == "retrieval":
        instance.retrieval_error = boom
    else:
        instance.vision_error = boom

    with pytest.raises(RuntimeError, match=f"{failure_stage} failed"):
        await getattr(instance, entrypoint)("Describe the figure", mode="mix")

    assert [name for name, _ in recorder.events] == [
        "on_query_start",
        "on_query_error",
    ]
    assert recorder.events[1][1]["query"] == "Describe the figure"
    assert recorder.events[1][1]["mode"] == "mix"
    assert recorder.events[1][1]["error"] is boom
    assert metrics.metrics["queries_executed"] == 0
    assert metrics.metrics["errors"] == [
        {"file": None, "error": f"{failure_stage} failed", "stage": "query"}
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("use_vlm", [True, False])
async def test_multimodal_query_emits_single_callback_pair_for_miss_and_cache_hit(
    harness, use_vlm
):
    instance, recorder, metrics = harness
    if not use_vlm:
        instance.vision_model_func = None
    expected_answer = "vision answer" if use_vlm else "text fallback answer"
    content = [{"type": "table", "table_data": "A,B\n1,2"}]

    first = await instance.aquery_with_multimodal(
        "Summarize table", content, mode="hybrid"
    )
    second = await instance.aquery_with_multimodal(
        "Summarize table", content, mode="hybrid"
    )

    assert first == expected_answer
    assert second == expected_answer
    assert [name for name, _ in recorder.events] == [
        "on_query_start",
        "on_query_complete",
        "on_query_start",
        "on_query_complete",
    ]
    for _, payload in recorder.events:
        assert payload["query"] == "Summarize table"
        assert payload["mode"] == "hybrid"
    assert recorder.events[1][1]["result_length"] == len(expected_answer)
    assert recorder.events[3][1]["result_length"] == len(expected_answer)
    assert metrics.metrics["queries_executed"] == 2


@pytest.mark.asyncio
async def test_multimodal_query_caption_failure_emits_query_error(harness):
    instance, recorder, metrics = harness
    instance.caption_error = RuntimeError("caption failed")

    with pytest.raises(RuntimeError, match="caption failed"):
        await instance.aquery_with_multimodal(
            "Summarize table",
            [{"type": "table", "table_data": "A,B\n1,2"}],
            mode="mix",
        )

    assert [name for name, _ in recorder.events] == [
        "on_query_start",
        "on_query_error",
    ]
    assert recorder.events[1][1]["query"] == "Summarize table"
    assert str(recorder.events[1][1]["error"]) == "caption failed"
    assert metrics.metrics["errors"] == [
        {"file": None, "error": "caption failed", "stage": "query"}
    ]


@pytest.mark.asyncio
async def test_concurrent_queries_keep_independent_callback_scopes(harness):
    instance, recorder, metrics = harness

    res1, res2 = await asyncio.gather(
        instance.aquery_with_multimodal(
            "q1", [{"type": "table", "table_data": "x,y"}], mode="mix"
        ),
        instance.aquery("q2", mode="local"),
    )

    assert res1 == "vision answer"
    assert res2 == "vision answer"
    starts = {
        (payload["query"], payload["mode"])
        for name, payload in recorder.events
        if name == "on_query_start"
    }
    completes = {
        (payload["query"], payload["mode"])
        for name, payload in recorder.events
        if name == "on_query_complete"
    }
    assert starts == {("q1", "mix"), ("q2", "local")}
    assert completes == {("q1", "mix"), ("q2", "local")}
    assert len(recorder.events) == 4
    assert metrics.metrics["queries_executed"] == 2


@pytest.mark.asyncio
async def test_query_in_child_task_reports_its_own_callbacks(harness):
    instance, recorder, metrics = harness
    retrieve = instance.lightrag.aquery

    async def nested(query, *args, **kwargs):
        if query == "parent":
            await asyncio.create_task(instance.aquery("child", mode="bypass"))
        return await retrieve(query, *args, **kwargs)

    instance.lightrag.aquery = nested
    await instance.aquery("parent", mode="bypass")
    assert metrics.metrics["queries_executed"] == 2
    assert [
        event["query"] for name, event in recorder.events if name == "on_query_start"
    ] == ["parent", "child"]


@pytest.mark.asyncio
async def test_multimodal_initialization_error_emits_callback(harness):
    instance, recorder, _ = harness

    async def unavailable():
        return {"success": False, "error": "offline"}

    instance._ensure_lightrag_initialized = unavailable
    with pytest.raises(RuntimeError, match="offline"):
        await instance.aquery_with_multimodal("query")
    assert [name for name, _ in recorder.events] == ["on_query_start", "on_query_error"]
