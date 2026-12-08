"""A failed caption-model call must leave the item unprocessed and retryable.

Each processor's ``generate_description_only`` used to catch the model error
and return ``str(modal_content)`` as the description. The batch then indexed
that dict repr as the item's chunk and entity, and marked the document fully
processed, so a transient model failure (timeout, rate limit) replaced the
item's content for good: an ordinary retry skipped the document.
"""

import asyncio
import atexit
import json
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import numpy as np
import pytest
from lightrag.utils import EmbeddingFunc, Tokenizer
from PIL import Image

import raganything.modalprocessors as modalprocessors
from raganything import RAGAnything, RAGAnythingConfig
from raganything.base import DocStatus
from raganything.parser import MineruParser


class ByteTokenizer:
    def encode(self, text):
        return list(text.encode("utf-8"))

    def decode(self, tokens):
        return bytes(tokens).decode("utf-8", errors="replace")


DESCRIPTION = "Recovered model description of the item."


def _content(kind, tmp_path):
    if kind == "image":
        path = tmp_path / "figure.png"
        Image.new("RGB", (4, 4), "red").save(path)
        return {"type": "image", "img_path": str(path), "page_idx": 0}
    if kind == "equation":
        return {"type": "equation", "latex": "E = mc^2", "page_idx": 0}
    return {
        "type": "table",
        "table_body": "| Region | Revenue |\n|---|---|\n| North | 42 |",
        "page_idx": 0,
    }


@pytest.fixture
def rag_and_model(monkeypatch, tmp_path):
    monkeypatch.setattr(MineruParser, "check_installation", lambda self: True)
    model = {"down": True}

    async def llm(prompt, system_prompt=None, **kwargs):
        if "detailed_description" not in str(prompt):
            return ""
        if model["down"]:
            raise RuntimeError("429 Too Many Requests")
        return json.dumps(
            {
                "detailed_description": DESCRIPTION,
                "entity_info": {
                    "entity_name": "Recovered Item",
                    "entity_type": "item",
                    "summary": "Recovered summary.",
                },
            }
        )

    async def embeddings(texts):
        return np.ones((len(texts), 8), dtype=np.float32)

    rag = RAGAnything(
        config=RAGAnythingConfig(
            working_dir=str(tmp_path / "rag"),
            parser_output_dir=str(tmp_path / "out"),
            display_content_stats=False,
        ),
        llm_model_func=llm,
        vision_model_func=llm,
        embedding_func=EmbeddingFunc(
            embedding_dim=8, max_token_size=8192, func=embeddings
        ),
        lightrag_kwargs={
            "workspace": f"caption-failure-{uuid.uuid4().hex}",
            "tokenizer": Tokenizer("bytes", ByteTokenizer()),
            "chunk_token_size": 512,
            "chunk_overlap_token_size": 16,
        },
    )
    return rag, model


async def _close(rag):
    await rag.finalize_storages()
    atexit.unregister(rag.close)
    workers = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
    for task in workers:
        task.cancel()
    await asyncio.gather(*workers, return_exceptions=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["table", "image", "equation"])
@pytest.mark.parametrize("with_text", [False, True])
async def test_caption_model_failure_fails_document_and_retry_recovers(
    rag_and_model, tmp_path, kind, with_text
):
    rag, model = rag_and_model
    content = [_content(kind, tmp_path)]
    if with_text:
        content.insert(0, {"type": "text", "text": "Annual report.", "page_idx": 0})
    try:
        with pytest.raises(RuntimeError, match="multimodal items"):
            await rag.insert_content_list(content, doc_id="doc-1")

        record = await rag.lightrag.doc_status.get_by_id("doc-1")
        assert record["status"] == DocStatus.FAILED
        assert not await rag.is_document_fully_processed("doc-1")
        chunks = await rag.lightrag.text_chunks.get_by_ids(record["chunks_list"])
        # Nothing stands in for the item: no raw dict repr, no placeholder entity.
        assert not any(chunk and chunk.get("is_multimodal") for chunk in chunks)
        assert not any(
            "'type': " in (chunk or {}).get("content", "") for chunk in chunks
        )

        model["down"] = False
        await rag.insert_content_list(content, doc_id="doc-1")

        assert await rag.is_document_fully_processed("doc-1")
        record = await rag.lightrag.doc_status.get_by_id("doc-1")
        chunks = await rag.lightrag.text_chunks.get_by_ids(record["chunks_list"])
        modal = [chunk for chunk in chunks if chunk.get("is_multimodal")]
        assert modal and all(DESCRIPTION in chunk["content"] for chunk in modal)
    finally:
        await _close(rag)


PROCESSORS = {
    "image": modalprocessors.ImageModalProcessor,
    "table": modalprocessors.TableModalProcessor,
    "equation": modalprocessors.EquationModalProcessor,
    "generic": modalprocessors.GenericModalProcessor,
}


def _lightrag_stub():
    return SimpleNamespace(
        text_chunks=None,
        chunks_vdb=None,
        entities_vdb=None,
        relationships_vdb=None,
        chunk_entity_relation_graph=None,
        embedding_func=None,
        llm_model_func=None,
        llm_response_cache=None,
        tokenizer=SimpleNamespace(encode=list),
        _build_global_config=lambda: {},
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", sorted(PROCESSORS))
async def test_generate_description_only_propagates_model_errors(kind, tmp_path):
    model = AsyncMock(side_effect=TimeoutError("model timed out"))
    processor = PROCESSORS[kind](_lightrag_stub(), modal_caption_func=model)
    item = _content(kind, tmp_path) if kind != "generic" else {"type": "chart"}

    with pytest.raises(modalprocessors.ModalCaptionError) as raised:
        await processor.generate_description_only(item, kind)

    assert isinstance(raised.value.__cause__, TimeoutError)
    model.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", sorted(PROCESSORS))
async def test_unparseable_model_reply_still_uses_the_reply(kind, tmp_path):
    model = AsyncMock(return_value="A plain-text reply without JSON.")
    processor = PROCESSORS[kind](_lightrag_stub(), modal_caption_func=model)
    item = _content(kind, tmp_path) if kind != "generic" else {"type": "chart"}

    description, entity = await processor.generate_description_only(item, kind)

    assert "A plain-text reply without JSON." in description
    assert entity["entity_name"]


@pytest.mark.asyncio
async def test_mixed_caption_retry_indexes_each_item_once(rag_and_model, tmp_path):
    rag, model = rag_and_model
    try:
        await rag._ensure_lightrag_initialized()
        image_model = AsyncMock(
            return_value=json.dumps(
                {
                    "detailed_description": "A blue label.",
                    "entity_info": {
                        "entity_name": "Label",
                        "entity_type": "image",
                        "summary": "Label",
                    },
                }
            )
        )
        rag.modal_processors["image"].modal_caption_func = image_model
        items = [_content("image", tmp_path), _content("table", tmp_path)]
        with pytest.raises(RuntimeError, match="multimodal items"):
            await rag.insert_content_list(items, doc_id="mixed")
        image_model.assert_awaited_once()
        status = await rag.lightrag.doc_status.get_by_id("mixed")
        assert status["status"] == DocStatus.FAILED
        assert not status.get("chunks_list")
        model["down"] = False
        await rag.insert_content_list(items, doc_id="mixed")
        status = await rag.lightrag.doc_status.get_by_id("mixed")
        assert len(status["chunks_list"]) == 2
    finally:
        await _close(rag)
