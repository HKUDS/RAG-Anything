"""Per-document graph opt-out against real LightRAG storages."""

import asyncio
import atexit
import multiprocessing
import uuid
from unittest.mock import patch

import numpy as np
import pytest
from lightrag.utils import EmbeddingFunc, Tokenizer

from raganything import RAGAnything, RAGAnythingConfig
from raganything.base import DocStatus
from raganything.parser import MineruParser


class Codec:
    def encode(self, text):
        return list(text.encode())

    def decode(self, tokens):
        return bytes(tokens).decode(errors="replace")


async def embed(texts):
    return np.ones((len(texts), 8), dtype=np.float32)


class LlmState:
    """Mutable test state; the LLM itself is a plain function (LightRAG deep-copies it)."""

    def __init__(self):
        self.extractions = []
        self.gates = {}  # marker -> (started, release)

    def gate(self, marker):
        self.gates[marker] = (asyncio.Event(), asyncio.Event())
        return self.gates[marker]


def make_llm():
    """Extracts one entity per document: ALPHA from "alpha" text, BETA from "beta"."""
    state = LlmState()

    async def call(prompt, system_prompt=None, **kwargs):
        if "entity_info" in prompt:  # multimodal description request
            if "caption" in state.gates:
                started, release = state.gates["caption"]
                started.set()
                await release.wait()
            return (
                '{"detailed_description": "A table about alpha.", "entity_info": '
                '{"entity_name": "Tbl", "entity_type": "table", "summary": "s"}}'
            )
        for marker, name in (("alpha", "ALPHA"), ("beta", "BETA")):
            if marker in prompt:
                state.extractions.append(name)
                if marker in state.gates:
                    started, release = state.gates[marker]
                    started.set()
                    await release.wait()
                return (
                    f"entity<|#|>{name}<|#|>organization<|#|>{name} entity.\n"
                    "<|COMPLETE|>"
                )
        return "<|COMPLETE|>"

    call.state = state
    return call


@pytest.fixture
def llm():
    return make_llm()


@pytest.fixture
def rag(tmp_path, monkeypatch, llm):
    return make_rag(tmp_path, monkeypatch, llm, f"controls-{uuid.uuid4().hex}")


def make_rag(tmp_path, monkeypatch, llm, workspace):
    monkeypatch.setattr(MineruParser, "check_installation", lambda self: True)
    return RAGAnything(
        config=RAGAnythingConfig(
            working_dir=str(tmp_path / "rag"),
            parser_output_dir=str(tmp_path / "output"),
            display_content_stats=False,
        ),
        llm_model_func=llm,
        embedding_func=EmbeddingFunc(embedding_dim=8, max_token_size=8192, func=embed),
        lightrag_kwargs={
            "workspace": workspace,
            "tokenizer": Tokenizer("synthetic", Codec()),
            "entity_extract_max_gleaning": 0,
        },
    )


async def close(rag):
    await rag.finalize_storages()
    atexit.unregister(rag.close)
    workers = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
    for task in workers:
        task.cancel()
    await asyncio.gather(*workers, return_exceptions=True)


def text(word):
    return [
        {"type": "text", "text": f"The {word} company sells widgets.", "page_idx": 0}
    ]


TABLE = {"type": "table", "table_body": "a | b\n1 | 2", "page_idx": 0}


async def has_node(rag, name):
    return await rag.lightrag.chunk_entity_relation_graph.has_node(name)


async def chunk_count(rag, doc_id):
    status = await rag.lightrag.doc_status.get_by_id(doc_id)
    ids = status["chunks_list"] if status else []
    return len([c for c in await rag.lightrag.text_chunks.get_by_ids(ids) if c])


@pytest.mark.asyncio
async def test_vector_only_document_has_chunks_but_no_graph(rag, llm):
    try:
        await rag.insert_content_list(
            text("alpha") + [TABLE],
            "a.pdf",
            doc_id="doc-a",
            extract_knowledge_graph=False,
        )
        status = await rag.lightrag.doc_status.get_by_id("doc-a")
        assert status["status"] == DocStatus.PROCESSED
        assert await rag.is_document_fully_processed("doc-a")
        assert await chunk_count(rag, "doc-a") >= 2  # text and table chunks
        assert llm.state.extractions == []
        assert not await has_node(rag, "ALPHA")
        assert not await has_node(rag, "Tbl (table)")
        assert not (await rag.lightrag.full_entities.get_by_id("doc-a"))
    finally:
        await close(rag)


@pytest.mark.asyncio
async def test_default_still_builds_graph_and_flag_is_per_document(rag, llm):
    try:
        await asyncio.gather(
            rag.insert_content_list(
                text("alpha"), "a.pdf", doc_id="doc-a", extract_knowledge_graph=False
            ),
            rag.insert_content_list(text("beta"), "b.pdf", doc_id="doc-b"),
        )
        assert llm.state.extractions == ["BETA"]
        assert await has_node(rag, "BETA")
        assert not await has_node(rag, "ALPHA")
        assert await chunk_count(rag, "doc-a") >= 1
        # Deletion clears the opt-out: re-ingesting later is a graph run.
        await rag.lightrag.adelete_by_doc_id("doc-a")
        await rag.insert_content_list(text("alpha"), "a.pdf", doc_id="doc-a")
        assert await has_node(rag, "ALPHA")
    finally:
        await close(rag)


@pytest.mark.asyncio
async def test_process_document_complete_honours_the_opt_out(rag, llm, tmp_path):
    (tmp_path / "a.txt").write_text(
        "The alpha company sells widgets.", encoding="utf-8"
    )
    try:
        await rag.process_document_complete(
            str(tmp_path / "a.txt"),
            output_dir=str(tmp_path / "out"),
            doc_id="doc-a",
            extract_knowledge_graph=False,
        )
        assert llm.state.extractions == []
        assert await chunk_count(rag, "doc-a") >= 1
        assert not await has_node(rag, "ALPHA")
    finally:
        await close(rag)


def test_vector_only_without_extraction_hook_fails_loudly():
    from types import SimpleNamespace

    from raganything.document_controls import Ingestion

    owner = SimpleNamespace(lightrag=SimpleNamespace())
    with pytest.raises(RuntimeError, match="_process_extract_entities"):
        Ingestion(owner, vector_only=True).add("doc")
    Ingestion(owner).add("doc")


@pytest.mark.asyncio
async def test_the_opt_out_ends_with_its_own_ingestion():
    from types import SimpleNamespace

    from raganything.document_controls import Ingestion, is_vector_only

    async def noop(chunks, *args, **kwargs):
        return []

    owner = SimpleNamespace(lightrag=SimpleNamespace(_process_extract_entities=noop))
    graph, vector = Ingestion(owner), Ingestion(owner, vector_only=True)
    vector.add("doc-1")
    graph.add("doc-1")  # same content id, graph requested
    assert await is_vector_only(owner.lightrag, "doc-1")
    vector.close()
    assert not await is_vector_only(owner.lightrag, "doc-1")
    graph.close()


async def fail_vector_insert(rag):
    await rag._ensure_lightrag_initialized()
    with patch.object(
        rag.lightrag.chunks_vdb, "upsert", side_effect=RuntimeError("vector outage")
    ):
        with pytest.raises(RuntimeError, match="vector outage"):
            await rag.insert_content_list(
                text("alpha"), "a.pdf", doc_id="doc-a", extract_knowledge_graph=False
            )
    assert (await rag.lightrag.doc_status.get_by_id("doc-a"))[
        "status"
    ] == DocStatus.FAILED
    assert rag.llm_model_func.state.extractions == []


def fail_in_child(tmp_path, workspace):
    async def run():
        with pytest.MonkeyPatch.context() as monkeypatch:
            rag = make_rag(tmp_path, monkeypatch, make_llm(), workspace)
            try:
                await fail_vector_insert(rag)
            finally:
                await close(rag)

    asyncio.run(run())


@pytest.mark.asyncio
@pytest.mark.parametrize("restart", [False, True])
async def test_vector_only_automatic_retry(rag, llm, tmp_path, restart):
    try:
        if restart:
            child = multiprocessing.get_context("spawn").Process(
                target=fail_in_child, args=(tmp_path, rag.lightrag_kwargs["workspace"])
            )
            child.start()
            child.join(90)
            if child.is_alive():
                child.terminate()
                child.join()
            assert child.exitcode == 0
        else:
            await fail_vector_insert(rag)

        await rag.insert_content_list(text("beta"), "b.pdf", doc_id="doc-b")
        for doc_id in ("doc-a", "doc-b"):
            status = await rag.lightrag.doc_status.get_by_id(doc_id)
            assert status["status"] == DocStatus.PROCESSED
            assert await chunk_count(rag, doc_id) >= 1
        assert llm.state.extractions == ["BETA"]
        assert await has_node(rag, "BETA")
        assert not await has_node(rag, "ALPHA")

        await rag.lightrag.adelete_by_doc_id("doc-a")
        await rag.insert_content_list(text("alpha"), "a.pdf", doc_id="doc-a")
        assert await has_node(rag, "ALPHA")
    finally:
        await close(rag)


@pytest.mark.asyncio
@pytest.mark.parametrize("fallback", [False, True])
async def test_vector_only_survives_forced_caption_retry(
    rag, llm, monkeypatch, fallback
):
    try:
        content = text("alpha") + [TABLE]
        await rag.insert_content_list(
            content, "a.pdf", doc_id="doc-a", extract_knowledge_graph=False
        )
        if fallback:

            async def fail_batch(chunks):
                raise RuntimeError("batch unavailable")

            monkeypatch.setattr(
                rag, "_store_chunks_to_lightrag_storage_type_aware", fail_batch
            )
        await rag.insert_content_list(
            content, "a.pdf", doc_id="doc-a", force_multimodal_reprocess=True
        )
        assert await rag.is_document_fully_processed("doc-a")
        assert await chunk_count(rag, "doc-a") >= 2
        assert llm.state.extractions == []
        assert not await has_node(rag, "Tbl (table)")
        assert not await rag.lightrag.full_entities.get_by_id("doc-a")
    finally:
        await close(rag)
