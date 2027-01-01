"""Per-document graph opt-out and cancellation against real LightRAG storages."""

import asyncio
import atexit
import multiprocessing
import uuid
from unittest.mock import patch

import numpy as np
import pytest
from lightrag import QueryParam
from lightrag.utils import EmbeddingFunc, Tokenizer

from raganything import DocumentCancelledError, RAGAnything, RAGAnythingConfig
from raganything.base import DocStatus
from raganything.modalprocessors import ModalCaptionError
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


async def check_vector_only_chunks(rag, llm):
    await rag._ensure_lightrag_initialized()
    assert await rag.is_document_fully_processed("doc-a")
    result = await rag.lightrag.aquery_data(
        "alpha", QueryParam(mode="naive", enable_rerank=False)
    )
    assert len(result["data"]["chunks"]) >= 2
    await assert_chunks_belong_to(rag, "doc-a")


@pytest.mark.asyncio
async def test_vector_only_document_has_chunks_but_no_graph(rag, llm, tmp_path):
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
        # The writer still has the chunks in memory. Check a fresh reader.
        await run_in_new_process(tmp_path, rag, check_vector_only_chunks)
    finally:
        await close(rag)


@pytest.mark.asyncio
@pytest.mark.parametrize("force", [False, True])
async def test_vector_only_table_save_failure_is_retryable(rag, llm, force):
    try:
        await rag._ensure_lightrag_initialized()
        if force:
            await rag.insert_content_list(
                [TABLE], "a.pdf", doc_id="doc-a", extract_knowledge_graph=False
            )
        with patch.object(
            rag.lightrag.chunks_vdb, "index_done_callback", return_value=False
        ) as save:
            with pytest.raises(RuntimeError, match="persist.*chunks"):
                await rag.insert_content_list(
                    [TABLE],
                    "a.pdf",
                    doc_id="doc-a",
                    extract_knowledge_graph=False,
                    force_multimodal_reprocess=force,
                )
            save.assert_awaited_once()
        status = await rag.get_document_processing_status("doc-a")
        assert status["status"] == DocStatus.FAILED
        assert not status["multimodal_processed"]

        await rag.insert_content_list(
            [TABLE], "a.pdf", doc_id="doc-a", extract_knowledge_graph=False
        )
        assert await rag.is_document_fully_processed("doc-a")
        assert llm.state.extractions == []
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


def queue(rag, name, path=None):
    """A batch's queue slot for a file, as process_folder_complete registers it."""
    slot = rag._ingestion(queued=True)
    slot.add(name)
    slot.add_path(path or name)
    return slot


@pytest.mark.asyncio
async def test_cancelling_one_running_document_leaves_the_other_intact(rag, llm):
    started, release = llm.state.gate("beta")
    try:
        doc_a = asyncio.create_task(
            rag.insert_content_list(text("alpha"), "a.pdf", doc_id="doc-a")
        )
        doc_b = asyncio.create_task(
            rag.insert_content_list(text("beta"), "b.pdf", doc_id="doc-b")
        )
        await asyncio.wait_for(started.wait(), 30)  # B is inside entity extraction
        assert rag.cancel_document("doc-b") is True
        release.set()

        with pytest.raises(DocumentCancelledError):
            await asyncio.wait_for(doc_b, 30)
        await asyncio.wait_for(doc_a, 30)

        record_a = await rag.lightrag.doc_status.get_by_id("doc-a")
        assert record_a["status"] == DocStatus.PROCESSED
        assert await has_node(rag, "ALPHA")
        assert not await has_node(rag, "BETA")
        record_b = await rag.lightrag.doc_status.get_by_id("doc-b")
        assert record_b is None or record_b["status"] == DocStatus.FAILED
        # LightRAG's workspace-wide switch must stay untouched.
        pipeline = await rag._lightrag_pipeline_status()
        assert not pipeline.get("cancellation_requested")
    finally:
        await close(rag)


@pytest.mark.asyncio
async def test_cancel_before_start_and_unknown_document(rag):
    try:
        assert rag.cancel_document("nothing-here") is False
        await rag._ensure_lightrag_initialized()
        # A document queued by a batch is "active" before its turn comes.
        slot = queue(rag, "queued.pdf")
        assert rag.cancel_document("queued.pdf") is True
        with pytest.raises(DocumentCancelledError):
            await rag.insert_content_list(text("beta"), "queued.pdf", doc_id="doc-q")
        assert not await has_node(rag, "BETA")
        assert await rag.lightrag.doc_status.get_by_id("doc-q") is None
        slot.close()  # the batch's own registration
        # Resubmitting later is a new request, not a cancelled one.
        await rag.insert_content_list(text("beta"), "queued.pdf", doc_id="doc-q")
        assert await has_node(rag, "BETA")
    finally:
        await close(rag)


@pytest.mark.asyncio
async def test_cancel_stops_before_multimodal_stage(rag, llm):
    started, release = llm.state.gate("alpha")
    try:
        task = asyncio.create_task(
            rag.insert_content_list(text("alpha") + [TABLE], "a.pdf", doc_id="doc-a")
        )
        await asyncio.wait_for(started.wait(), 30)
        assert rag.cancel_document("a.pdf") is True  # by file reference
        release.set()
        with pytest.raises(DocumentCancelledError):
            await asyncio.wait_for(task, 30)
        assert not await has_node(rag, "ALPHA")
        assert not await has_node(rag, "Tbl (table)")
        assert await chunk_count(rag, "doc-a") == 0
    finally:
        await close(rag)


@pytest.mark.asyncio
async def test_process_document_complete_honours_both_controls(rag, llm, tmp_path):
    (tmp_path / "a.txt").write_text(
        "The alpha company sells widgets.", encoding="utf-8"
    )
    (tmp_path / "b.txt").write_text("The beta company sells widgets.", encoding="utf-8")
    started, release = llm.state.gate("beta")
    try:
        await rag.process_document_complete(
            str(tmp_path / "a.txt"),
            output_dir=str(tmp_path / "out"),
            doc_id="doc-a",
            extract_knowledge_graph=False,
        )
        assert llm.state.extractions == []
        assert await chunk_count(rag, "doc-a") >= 1

        task = asyncio.create_task(
            rag.process_document_complete(
                str(tmp_path / "b.txt"),
                output_dir=str(tmp_path / "out"),
                doc_id="doc-b",
            )
        )
        await asyncio.wait_for(started.wait(), 30)
        assert rag.cancel_document("doc-b") is True
        release.set()
        with pytest.raises(DocumentCancelledError):
            await asyncio.wait_for(task, 30)
        assert not await has_node(rag, "BETA")
        assert await chunk_count(rag, "doc-b") == 0
        assert await chunk_count(rag, "doc-a") >= 1  # the other document is intact
    finally:
        await close(rag)


@pytest.mark.asyncio
async def test_deleting_a_kept_cancelled_document_clears_its_marker(rag):
    try:
        await rag._ensure_lightrag_initialized()
        run = rag._ingestion()
        run.add("doc-k")
        assert rag.cancel_document("doc-k") is True
        run.cancelled, run.cleaned, run.doc_id = True, False, "doc-k"
        run.close()  # the delete was refused: the marker is kept
        controls = rag.lightrag._raganything_document_controls
        assert "doc-k" in controls.kept
        await rag.adelete_by_doc_id("doc-k")
        assert "doc-k" not in controls.kept
    finally:
        await close(rag)


@pytest.mark.asyncio
async def test_cancelled_resubmission_keeps_the_indexed_document(rag, llm):
    try:
        await rag.insert_content_list(text("alpha"), "a.pdf", doc_id="doc-a")
        before = await rag.lightrag.doc_status.get_by_id("doc-a")
        assert before["status"] == DocStatus.PROCESSED
        chunks = await chunk_count(rag, "doc-a")
        assert chunks >= 1 and await has_node(rag, "ALPHA")

        # The same document is submitted again and cancelled while it is queued.
        slot = queue(rag, "a.pdf")
        assert rag.cancel_document("a.pdf") is True
        with pytest.raises(DocumentCancelledError):
            await rag.insert_content_list(text("alpha"), "a.pdf", doc_id="doc-a")
        slot.close()

        after = await rag.lightrag.doc_status.get_by_id("doc-a")
        assert after["status"] == DocStatus.PROCESSED
        assert after["chunks_list"] == before["chunks_list"]
        assert await chunk_count(rag, "doc-a") == chunks
        assert await has_node(rag, "ALPHA")
        assert not any(  # nothing of it is pending cleanup
            "doc-a" in c.kept for c in [rag.lightrag._raganything_document_controls]
        )
    finally:
        await close(rag)


@pytest.mark.asyncio
@pytest.mark.parametrize("caller_timeout", [False, True])
async def test_cancelled_run_of_an_indexed_document_restores_its_status(
    rag, llm, caller_timeout
):
    try:
        await rag.insert_content_list(text("alpha") + [TABLE], "a.pdf", doc_id="doc-a")
        before = await rag.lightrag.doc_status.get_by_id("doc-a")
        started, release = llm.state.gate("caption")  # only the second run waits
        task = asyncio.create_task(
            rag.insert_content_list(
                text("alpha") + [TABLE],
                "a.pdf",
                doc_id="doc-a",
                force_multimodal_reprocess=True,
            )
        )
        await asyncio.wait_for(started.wait(), 30)  # re-captioning the table
        assert rag.cancel_document("doc-a") is True
        if caller_timeout:
            task.cancel()
        with pytest.raises(
            asyncio.CancelledError if caller_timeout else DocumentCancelledError
        ):
            await asyncio.wait_for(task, 10)
        release.set()
        after = await rag.lightrag.doc_status.get_by_id("doc-a")
        assert after["status"] == DocStatus.PROCESSED
        assert after["error_msg"] == before["error_msg"]
        assert await chunk_count(rag, "doc-a") >= 2
        assert await has_node(rag, "ALPHA")
    finally:
        await close(rag)


@pytest.mark.asyncio
async def test_cancelled_vector_only_resubmission_does_not_mark_indexed_doc_vector_only(
    rag, llm
):
    from raganything.document_controls import is_vector_only

    try:
        await rag.insert_content_list(text("alpha") + [TABLE], "a.pdf", doc_id="doc-a")
        before = await rag.lightrag.doc_status.get_by_id("doc-a")
        started, release = llm.state.gate("caption")
        task = asyncio.create_task(
            rag.insert_content_list(
                text("alpha") + [TABLE],
                "a.pdf",
                doc_id="doc-a",
                force_multimodal_reprocess=True,
                extract_knowledge_graph=False,
            )
        )
        await asyncio.wait_for(started.wait(), 30)
        assert rag.cancel_document("doc-a") is True
        with pytest.raises(DocumentCancelledError):
            await asyncio.wait_for(task, 10)
        release.set()
        after = await rag.lightrag.doc_status.get_by_id("doc-a")
        assert after["status"] == DocStatus.PROCESSED
        assert after.get("metadata") == before.get("metadata")
        assert not await is_vector_only(rag.lightrag, "doc-a")
    finally:
        await close(rag)


@pytest.mark.asyncio
async def test_cancelled_document_with_shared_text_chunk_is_kept_for_cleanup(rag, llm):
    started, release = llm.state.gate("caption")
    try:
        await rag.insert_content_list(text("alpha"), "a.pdf", doc_id="doc-a")
        before = await rag.lightrag.doc_status.get_by_id("doc-a")
        readable_before = await chunk_count(rag, "doc-a")

        task = asyncio.create_task(
            rag.insert_content_list(text("alpha") + [TABLE], "b.pdf", doc_id="doc-b")
        )
        await asyncio.wait_for(started.wait(), 30)
        record_b = await rag.lightrag.doc_status.get_by_id("doc-b")
        assert set(before["chunks_list"]) & set(record_b["chunks_list"])

        assert rag.cancel_document("doc-b") is True
        with pytest.raises(DocumentCancelledError):
            await asyncio.wait_for(task, 10)

        after = await rag.lightrag.doc_status.get_by_id("doc-a")
        assert after["chunks_list"] == before["chunks_list"]
        assert await chunk_count(rag, "doc-a") == readable_before
        kept = await rag.lightrag.doc_status.get_by_id("doc-b")
        assert kept["status"] == DocStatus.FAILED
        assert kept["error_msg"] == "Cancelled by user"
        # Submitting B again is a new request: its leftover goes, A keeps its own.
        await rag.insert_content_list(text("alpha"), "b.pdf", doc_id="doc-b")
        again = await rag.lightrag.doc_status.get_by_id("doc-b")
        assert again["status"] == DocStatus.PROCESSED
        assert await chunk_count(rag, "doc-a") == readable_before
    finally:
        release.set()
        await close(rag)


@pytest.mark.asyncio
async def test_cancel_is_rejected_after_multimodal_commit_starts(rag, llm, monkeypatch):
    commit_started = asyncio.Event()
    release_commit = asyncio.Event()
    try:
        await rag.insert_content_list(text("alpha"), "a.pdf", doc_id="doc-a")
        original_mark = rag._mark_multimodal_processing_complete

        async def paused_mark(doc_id):
            commit_started.set()
            await release_commit.wait()
            await original_mark(doc_id)

        monkeypatch.setattr(rag, "_mark_multimodal_processing_complete", paused_mark)
        task = asyncio.create_task(
            rag.insert_content_list(
                text("alpha") + [TABLE],
                "a.pdf",
                doc_id="doc-a",
                force_multimodal_reprocess=True,
            )
        )
        await asyncio.wait_for(commit_started.wait(), 30)

        assert rag.cancel_document("doc-a") is False
        release_commit.set()
        assert await asyncio.wait_for(task, 30) == "doc-a"
        assert await has_node(rag, "Tbl (table)")
        assert await chunk_count(rag, "doc-a") >= 2
    finally:
        release_commit.set()
        await close(rag)


@pytest.mark.asyncio
async def test_cancellable_closes_unstarted_coroutine_when_already_cancelled(rag):
    from raganything.document_controls import cancellable

    try:
        await rag._ensure_lightrag_initialized()
        run = rag._ingestion()
        run.add("doc-a")
        assert rag.cancel_document("doc-a") is True
        pending = asyncio.sleep(0)
        with pytest.raises(DocumentCancelledError):
            await cancellable(rag.lightrag, ("doc-a",), pending)
        assert pending.cr_frame is None
        run.close()
    finally:
        await close(rag)


@pytest.mark.asyncio
async def test_cancelling_one_of_two_same_named_files_leaves_the_other(rag, tmp_path):
    first, second = tmp_path / "x" / "a.pdf", tmp_path / "y" / "a.pdf"
    try:
        await rag._ensure_lightrag_initialized()
        slots = [queue(rag, "a.pdf", first), queue(rag, "a.pdf", second)]
        with pytest.raises(ValueError, match="different files"):
            rag.cancel_document("a.pdf")  # which of the two?
        assert not any(slot.requested for slot in slots)

        assert rag.cancel_document(str(first)) is True
        assert [slot.requested for slot in slots] == [True, False]
        with pytest.raises(DocumentCancelledError):
            await rag.insert_content_list(text("alpha"), str(first), doc_id="doc-1")
        await rag.insert_content_list(text("beta"), str(second), doc_id="doc-2")
        assert await has_node(rag, "BETA") and not await has_node(rag, "ALPHA")
        assert (await rag.lightrag.doc_status.get_by_id("doc-2"))["status"] == (
            DocStatus.PROCESSED
        )
        for slot in slots:
            slot.close()
    finally:
        await close(rag)


@pytest.mark.asyncio
async def test_resubmitting_while_the_cleanup_is_deferred_waits_for_it(rag, llm):
    from lightrag.base import DeletionResult

    started, release = llm.state.gate("beta")
    busy = {"on": True}
    try:
        await rag._ensure_lightrag_initialized()
        real_delete = rag.lightrag.adelete_by_doc_id

        async def maybe_busy(doc_id, *args, **kwargs):
            if busy["on"]:
                return DeletionResult(
                    status="not_allowed", doc_id=doc_id, message="busy", status_code=403
                )
            return await real_delete(doc_id, *args, **kwargs)

        rag.lightrag.adelete_by_doc_id = maybe_busy
        task = asyncio.create_task(
            rag.insert_content_list(text("beta"), "b.pdf", doc_id="doc-b")
        )
        await asyncio.wait_for(started.wait(), 30)
        rag.cancel_document("doc-b")
        release.set()
        with pytest.raises(DocumentCancelledError):
            await asyncio.wait_for(task, 10)
        record = await rag.lightrag.doc_status.get_by_id("doc-b")
        assert record["error_msg"] == "Cancelled by user"  # kept: LightRAG is busy

        llm.state.gates.pop("beta")
        again = asyncio.create_task(
            rag.insert_content_list(text("beta"), "b.pdf", doc_id="doc-b")
        )
        await asyncio.sleep(1.2)
        assert not again.done()  # it waits for the earlier run's debris to go
        busy["on"] = False
        await asyncio.wait_for(again, 30)

        record = await rag.lightrag.doc_status.get_by_id("doc-b")
        assert record["status"] == DocStatus.PROCESSED
        assert record["error_msg"] in ("", None)
        assert await has_node(rag, "BETA")
        await asyncio.sleep(1.5)  # the old background retry must not delete it
        assert await rag.lightrag.doc_status.get_by_id("doc-b")
    finally:
        await close(rag)


@pytest.mark.asyncio
async def test_cancel_interrupts_an_llm_call_that_is_in_flight(rag, llm):
    started, release = llm.state.gate("beta")  # not released until the end
    try:
        task = asyncio.create_task(
            rag.insert_content_list(text("beta"), "b.pdf", doc_id="doc-b")
        )
        await asyncio.wait_for(started.wait(), 30)
        assert rag.cancel_document("doc-b") is True
        with pytest.raises(DocumentCancelledError):
            await asyncio.wait_for(task, 10)  # does not wait for the LLM reply
        assert not await has_node(rag, "BETA")
    finally:
        # LightRAG's worker still runs the request it already sent; let it end.
        release.set()
        await close(rag)


@pytest.mark.asyncio
async def test_cancel_interrupts_multimodal_captioning_in_flight(rag, llm):
    started, _release = llm.state.gate("caption")  # never released
    try:
        task = asyncio.create_task(
            rag.insert_content_list(text("alpha") + [TABLE], "a.pdf", doc_id="doc-a")
        )
        await asyncio.wait_for(started.wait(), 30)
        assert rag.cancel_document("doc-a") is True
        with pytest.raises(DocumentCancelledError):
            await asyncio.wait_for(task, 10)
        assert not await has_node(rag, "Tbl (table)")
        assert await chunk_count(rag, "doc-a") == 0
    finally:
        await close(rag)


@pytest.mark.asyncio
@pytest.mark.parametrize("cancel_document_first", [False, True])
@pytest.mark.parametrize("via_file", [False, True])
async def test_caller_cancellation_drains_caption_cleanup(
    rag, monkeypatch, cancel_document_first, via_file
):
    started, cleaning = asyncio.Event(), asyncio.Event()
    release, closed = asyncio.Event(), asyncio.Event()
    content = text("alpha") + [TABLE]

    async def parse(*args, **kwargs):
        return content, "doc-a"

    async def caption(**kwargs):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cleaning.set()
            await release.wait()
            closed.set()

    try:
        await rag._ensure_lightrag_initialized()
        monkeypatch.setattr(rag, "parse_document", parse)
        monkeypatch.setattr(
            rag.modal_processors["table"], "generate_chunk_sections", caption
        )
        task = asyncio.create_task(
            rag.process_document_complete("a.pdf")
            if via_file
            else rag.insert_content_list(content, "a.pdf", doc_id="doc-a")
        )
        await asyncio.wait_for(started.wait(), 30)
        assert await has_node(rag, "ALPHA")
        if cancel_document_first:
            assert rag.cancel_document("doc-a")
        else:
            task.cancel()
        await asyncio.wait_for(cleaning.wait(), 10)
        assert not task.done()
        if cancel_document_first:
            task.cancel()  # Caller times out during cancel_document cleanup.
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 10)
        assert closed.is_set()
        if cancel_document_first:
            assert not await has_node(rag, "ALPHA")
            await rag.insert_content_list(text("beta"), "a.pdf", doc_id="doc-a")
            assert await has_node(rag, "BETA")
            result = await rag.lightrag.aquery_data(
                "beta", QueryParam(mode="naive", enable_rerank=False)
            )
            assert [c["content"] for c in result["data"]["chunks"]] == [
                text("beta")[0]["text"]
            ]
        else:
            assert await has_node(rag, "ALPHA")
    finally:
        release.set()
        await close(rag)


@pytest.mark.asyncio
async def test_caller_cancellation_during_document_discard(rag, llm, monkeypatch):
    started, _ = llm.state.gate("caption")
    cleaning, release = asyncio.Event(), asyncio.Event()
    discard = rag._discard_cancelled_document

    async def slow_discard(doc_id):
        cleaning.set()
        await release.wait()
        return await discard(doc_id)

    monkeypatch.setattr(rag, "_discard_cancelled_document", slow_discard)
    try:
        task = asyncio.create_task(
            rag.insert_content_list(text("alpha") + [TABLE], "a.pdf", doc_id="doc-a")
        )
        await asyncio.wait_for(started.wait(), 30)
        assert rag.cancel_document("doc-a")
        await asyncio.wait_for(cleaning.wait(), 10)
        for _ in range(2):
            task.cancel()
            await asyncio.sleep(0)
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(task, 10)
        assert not await has_node(rag, "ALPHA")
        assert await chunk_count(rag, "doc-a") == 0
    finally:
        release.set()
        await close(rag)


@pytest.mark.asyncio
async def test_cancel_returns_while_the_parser_is_still_running(rag, tmp_path):
    (tmp_path / "a.txt").write_text("The alpha company.", encoding="utf-8")
    parsing = asyncio.Event()

    async def slow_parse(*args, **kwargs):
        parsing.set()
        await asyncio.sleep(60)

    rag.parse_document = slow_parse
    try:
        task = asyncio.create_task(
            rag.process_document_complete(
                str(tmp_path / "a.txt"), output_dir=str(tmp_path / "out")
            )
        )
        await asyncio.wait_for(parsing.wait(), 30)
        assert rag.cancel_document("a.txt") is True
        with pytest.raises(DocumentCancelledError):
            await asyncio.wait_for(task, 10)
    finally:
        await close(rag)


@pytest.mark.asyncio
async def test_busy_pipeline_defers_cleanup_until_lightrag_accepts(rag, llm):
    from lightrag.base import DeletionResult

    started, release = llm.state.gate("beta")
    refusals = []
    try:
        await rag._ensure_lightrag_initialized()
        real_delete = rag.lightrag.adelete_by_doc_id

        async def busy_then_real(doc_id, *args, **kwargs):
            if len(refusals) < 2:  # LightRAG is busy with other documents
                refusals.append(doc_id)
                return DeletionResult(
                    status="not_allowed",
                    doc_id=doc_id,
                    message="busy",
                    status_code=403,
                )
            return await real_delete(doc_id, *args, **kwargs)

        rag.lightrag.adelete_by_doc_id = busy_then_real
        task = asyncio.create_task(
            rag.insert_content_list(text("beta"), "b.pdf", doc_id="doc-b")
        )
        await asyncio.wait_for(started.wait(), 30)
        rag.cancel_document("doc-b")
        release.set()
        with pytest.raises(DocumentCancelledError):
            await asyncio.wait_for(task, 10)
        record = await rag.lightrag.doc_status.get_by_id("doc-b")
        assert record["status"] == DocStatus.FAILED  # kept for now
        assert record["error_msg"] == "Cancelled by user"

        for _ in range(100):  # the background retry deletes it when allowed
            if await rag.lightrag.doc_status.get_by_id("doc-b") is None:
                break
            await asyncio.sleep(0.2)
        assert await rag.lightrag.doc_status.get_by_id("doc-b") is None
        assert len(refusals) == 2
        assert not await has_node(rag, "BETA")
    finally:
        await close(rag)


async def cancel_shared_text_document(rag, llm):
    """A is indexed, then B (same text plus a table) is cancelled mid-caption."""
    started, _release = llm.state.gate("caption")  # never released
    await rag.insert_content_list(text("alpha"), "a.pdf", doc_id="doc-a")
    task = asyncio.create_task(
        rag.insert_content_list(text("alpha") + [TABLE], "b.pdf", doc_id="doc-b")
    )
    await asyncio.wait_for(started.wait(), 30)
    assert rag.cancel_document("doc-b") is True
    with pytest.raises(DocumentCancelledError):
        await asyncio.wait_for(task, 10)


async def cancel_while_deletion_is_refused(rag, llm):
    """B is cancelled while LightRAG is too busy to delete it."""
    from lightrag.base import DeletionResult

    async def busy(doc_id, *args, **kwargs):
        return DeletionResult(
            status="not_allowed", doc_id=doc_id, message="busy", status_code=403
        )

    started, release = llm.state.gate("beta")
    await rag._ensure_lightrag_initialized()
    rag.lightrag.adelete_by_doc_id = busy
    task = asyncio.create_task(
        rag.insert_content_list(text("beta"), "b.pdf", doc_id="doc-b")
    )
    await asyncio.wait_for(started.wait(), 30)
    assert rag.cancel_document("doc-b") is True
    release.set()
    with pytest.raises(DocumentCancelledError):
        await asyncio.wait_for(task, 10)


def cancel_in_child(tmp_path, workspace, scenario):
    async def run():
        with pytest.MonkeyPatch.context() as monkeypatch:
            llm = make_llm()
            rag = make_rag(tmp_path, monkeypatch, llm, workspace)
            try:
                await scenario(rag, llm)
            finally:
                await close(rag)

    asyncio.run(run())


async def run_in_new_process(tmp_path, rag, scenario):
    child = multiprocessing.get_context("spawn").Process(
        target=cancel_in_child,
        args=(tmp_path, rag.lightrag_kwargs["workspace"], scenario),
    )
    child.start()
    child.join(90)
    if child.is_alive():
        child.terminate()
        child.join()
    assert child.exitcode == 0


async def assert_still_cancelled(rag, doc_id):
    record = await rag.lightrag.doc_status.get_by_id(doc_id)
    assert record["status"] == DocStatus.FAILED
    assert record["error_msg"] == "Cancelled by user"


async def assert_chunks_belong_to(rag, doc_id):
    record = await rag.lightrag.doc_status.get_by_id(doc_id)
    assert record["chunks_list"]
    for chunk_id in record["chunks_list"]:
        assert (await rag.lightrag.text_chunks.get_by_id(chunk_id))[
            "full_doc_id"
        ] == doc_id
        assert (await rag.lightrag.chunks_vdb.get_by_id(chunk_id))[
            "full_doc_id"
        ] == doc_id


@pytest.mark.asyncio
@pytest.mark.parametrize("restart", [False, True])
async def test_cancellation_survives_recovery_and_releases_shared_chunks(
    rag, llm, tmp_path, restart
):
    try:
        if restart:
            await run_in_new_process(tmp_path, rag, cancel_shared_text_document)
        else:
            await cancel_shared_text_document(rag, llm)

        # An unrelated insert triggers LightRAG's automatic recovery.
        await rag.insert_content_list(text("gamma"), "c.pdf", doc_id="doc-c")
        await assert_still_cancelled(rag, "doc-b")
        await assert_chunks_belong_to(rag, "doc-a")

        # A late write of LightRAG's own cannot lift the cancellation either.
        record = await rag.lightrag.doc_status.get_by_id("doc-b")
        await rag.lightrag.doc_status.upsert(
            {"doc-b": {**record, "error_msg": "content not found", "metadata": {}}}
        )
        await assert_still_cancelled(rag, "doc-b")

        # Explicit cleanup of the cancelled record leaves the other document alone.
        assert (await rag.adelete_by_doc_id("doc-b"))["status"] == "success"
        await assert_chunks_belong_to(rag, "doc-a")
    finally:
        await close(rag)


@pytest.mark.asyncio
async def test_deferred_cancellation_survives_a_restart(rag, llm, tmp_path):
    try:
        await run_in_new_process(tmp_path, rag, cancel_while_deletion_is_refused)
        await rag.insert_content_list(text("gamma"), "c.pdf", doc_id="doc-c")
        await assert_still_cancelled(rag, "doc-b")
        assert not await has_node(rag, "BETA")

        # Submitting it again is a new request: the leftover goes, then it ingests.
        await rag.insert_content_list(text("beta"), "b.pdf", doc_id="doc-b")
        assert (await rag.lightrag.doc_status.get_by_id("doc-b"))["status"] == (
            DocStatus.PROCESSED
        )
        assert await has_node(rag, "BETA")
    finally:
        await close(rag)


@pytest.mark.asyncio
async def test_unprovable_chunk_ownership_blocks_resubmission(rag, llm, monkeypatch):
    try:
        await rag._ensure_lightrag_initialized()

        async def unavailable(*args, **kwargs):
            raise RuntimeError("status listing unavailable")

        monkeypatch.setattr(rag.lightrag.doc_status, "get_docs_paginated", unavailable)
        await cancel_shared_text_document(rag, llm)

        await assert_still_cancelled(rag, "doc-b")
        with pytest.raises(RuntimeError, match="may share chunks"):
            await rag.insert_content_list(text("alpha"), "b.pdf", doc_id="doc-b")
        await assert_still_cancelled(rag, "doc-b")
        assert await chunk_count(rag, "doc-a") >= 1
    finally:
        await close(rag)


@pytest.mark.asyncio
async def test_cancelling_one_submission_of_a_document_leaves_the_other(rag, llm):
    started, release = llm.state.gate("beta")
    try:
        first = asyncio.create_task(
            rag.insert_content_list(text("beta"), "one.pdf", doc_id="doc-b")
        )
        await asyncio.wait_for(started.wait(), 30)
        second = asyncio.create_task(
            rag.insert_content_list(text("beta"), "two.pdf", doc_id="doc-b")
        )
        await asyncio.sleep(0.5)  # the second one is waiting for the same text
        assert rag.cancel_document("one.pdf") is True
        release.set()

        with pytest.raises(DocumentCancelledError):
            await asyncio.wait_for(first, 30)
        assert await asyncio.wait_for(second, 30) == "doc-b"
        record = await rag.lightrag.doc_status.get_by_id("doc-b")
        assert record["status"] == DocStatus.PROCESSED
        assert await has_node(rag, "BETA")
    finally:
        release.set()
        await close(rag)


@pytest.mark.asyncio
async def test_shared_chunks_are_found_when_the_listing_omits_them(
    rag, llm, monkeypatch
):
    try:
        await rag._ensure_lightrag_initialized()
        real = rag.lightrag.doc_status.get_docs_paginated

        async def like_postgres(*args, **kwargs):
            records, total = await real(*args, **kwargs)
            for _, record in records:
                record.chunks_list = []  # PGDocStatusStorage does not fetch it
            return records, total

        monkeypatch.setattr(
            rag.lightrag.doc_status, "get_docs_paginated", like_postgres
        )
        await cancel_shared_text_document(rag, llm)
        await assert_chunks_belong_to(rag, "doc-a")
    finally:
        await close(rag)


@pytest.mark.asyncio
async def test_unprovable_chunk_ownership_blocks_explicit_cleanup(
    rag, llm, monkeypatch
):
    try:
        await rag._ensure_lightrag_initialized()

        async def unavailable(*args, **kwargs):
            raise RuntimeError("status listing unavailable")

        monkeypatch.setattr(rag.lightrag.doc_status, "get_docs_paginated", unavailable)
        await cancel_shared_text_document(rag, llm)

        assert (await rag.adelete_by_doc_id("doc-b"))["status"] == "failed"
        assert await chunk_count(rag, "doc-a") >= 1
    finally:
        await close(rag)


def hold_first_caption(rag, llm):
    started, release = asyncio.Event(), asyncio.Event()

    async def call(prompt, system_prompt=None, **kwargs):
        if "entity_info" in prompt and not started.is_set():
            started.set()
            await release.wait()
        return await llm(prompt, system_prompt, **kwargs)

    rag.llm_model_func = call
    return started, release


@pytest.mark.asyncio
async def test_cancel_after_the_other_submission_succeeded_keeps_it(rag, llm):
    started, release = hold_first_caption(rag, llm)
    content = text("alpha") + [TABLE]
    try:
        first = asyncio.create_task(
            rag.insert_content_list(content, "one.pdf", doc_id="doc-b")
        )
        await asyncio.wait_for(started.wait(), 30)
        await asyncio.wait_for(
            rag.insert_content_list(content, "two.pdf", doc_id="doc-b"), 30
        )
        assert rag.cancel_document("one.pdf") is True
        with pytest.raises(DocumentCancelledError):
            await asyncio.wait_for(first, 30)
        record = await rag.lightrag.doc_status.get_by_id("doc-b")
        assert record["status"] == DocStatus.PROCESSED
        assert await has_node(rag, "ALPHA")
        assert await chunk_count(rag, "doc-b") >= 2
    finally:
        release.set()
        await close(rag)


@pytest.mark.asyncio
@pytest.mark.parametrize("fails", ["early", "late", "both"])
async def test_caption_failure_keeps_a_concurrent_submission(rag, llm, fails):
    async def caption(prompt, system_prompt=None, **kwargs):
        if "entity_info" in prompt:
            # The first caption is held until the second submission finishes,
            # including any retry of its caption.
            turn = "late" if release.is_set() else "early"
            if fails in (turn, "both"):
                raise RuntimeError("caption model down")
        return await llm(prompt, system_prompt, **kwargs)

    async def finish(task, turn):
        if fails in (turn, "both"):
            with pytest.raises(ModalCaptionError, match="multimodal"):
                await asyncio.wait_for(task, 30)
        else:
            assert await asyncio.wait_for(task, 30) == "doc-b"

    started, release = hold_first_caption(rag, caption)
    content = text("alpha") + [TABLE]
    try:
        late = asyncio.create_task(
            rag.insert_content_list(content, "one.pdf", doc_id="doc-b")
        )
        await asyncio.wait_for(started.wait(), 30)
        await finish(
            rag.insert_content_list(content, "two.pdf", doc_id="doc-b"), "early"
        )
        release.set()
        await finish(late, "late")

        record = await rag.lightrag.doc_status.get_by_id("doc-b")
        if fails == "both":
            assert record["status"] == DocStatus.FAILED
            assert not await rag.is_document_fully_processed("doc-b")
        else:
            assert await rag.is_document_fully_processed("doc-b")
            assert not record.get("error_msg")
            assert await chunk_count(rag, "doc-b") >= 2
            assert await has_node(rag, "ALPHA")
    finally:
        release.set()
        await close(rag)


@pytest.mark.asyncio
@pytest.mark.parametrize("commit_fails", [False, True])
async def test_late_parse_failure_respects_the_other_commit(
    rag, monkeypatch, commit_fails
):
    started, release = asyncio.Event(), asyncio.Event()

    async def parse(*args, **kwargs):
        started.set()
        await release.wait()
        raise ValueError("parse failed")

    async def fail_commit(doc_id):
        raise OSError("completion write failed")

    monkeypatch.setattr(rag, "parse_document", parse)
    try:
        late = asyncio.create_task(
            rag.process_document_complete("one.pdf", doc_id="doc-b")
        )
        await asyncio.wait_for(started.wait(), 30)
        if commit_fails:
            monkeypatch.setattr(
                rag, "_mark_multimodal_processing_complete", fail_commit
            )
            with pytest.raises(OSError, match="completion write failed"):
                await rag.insert_content_list(text("alpha"), "two.pdf", doc_id="doc-b")
        else:
            await rag.insert_content_list(text("alpha"), "two.pdf", doc_id="doc-b")
        release.set()
        with pytest.raises(ValueError, match="parse failed"):
            await asyncio.wait_for(late, 30)
        record = await rag.lightrag.doc_status.get_by_id("doc-b")
        if commit_fails:
            assert record["status"] == DocStatus.FAILED
            assert record["error_msg"] == "parse failed"
        else:
            assert await rag.is_document_fully_processed("doc-b")
            assert not record.get("error_msg")
    finally:
        release.set()
        await close(rag)


@pytest.mark.asyncio
async def test_failed_forced_reprocessing_after_a_peer_commit_is_retryable(
    rag, monkeypatch
):
    started, release = asyncio.Event(), asyncio.Event()

    async def parse(*args, **kwargs):
        started.set()
        await release.wait()
        return [TABLE], "doc-b"

    async def broken(*args, **kwargs):
        raise RuntimeError("caption model down")

    monkeypatch.setattr(rag, "parse_document", parse)
    try:
        late = asyncio.create_task(
            rag.process_document_complete(
                "one.pdf", doc_id="doc-b", force_multimodal_reprocess=True
            )
        )
        await asyncio.wait_for(started.wait(), 30)
        await rag.insert_content_list([TABLE], "two.pdf", doc_id="doc-b")
        assert await rag.is_document_fully_processed("doc-b")

        # Only now does the delayed submission start its own write.
        with monkeypatch.context() as patcher:
            patcher.setattr(rag.modal_processors["table"], "modal_caption_func", broken)
            release.set()
            with pytest.raises(ModalCaptionError):
                await asyncio.wait_for(late, 30)
        status = await rag.get_document_processing_status("doc-b")
        assert status["status"] == DocStatus.FAILED
        assert not status["multimodal_processed"]
        await rag.insert_content_list([TABLE], "one.pdf", doc_id="doc-b")
        assert await rag.is_document_fully_processed("doc-b")
    finally:
        release.set()
        await close(rag)


@pytest.mark.asyncio
async def test_cancelling_both_submissions_one_after_the_other(rag, llm):
    extracting, extract = llm.state.gate("alpha")
    captions = [asyncio.Event(), asyncio.Event()]
    seen = []

    async def call(prompt, system_prompt=None, **kwargs):
        if "entity_info" in prompt:
            seen.append(prompt)
            captions[min(len(seen), 2) - 1].set()
            await asyncio.Event().wait()  # only a cancel ends it
        return await llm(prompt, system_prompt, **kwargs)

    rag.llm_model_func = call
    content = text("alpha") + [TABLE]
    try:
        first = asyncio.create_task(
            rag.insert_content_list(content, "one.pdf", doc_id="doc-b")
        )
        await asyncio.wait_for(extracting.wait(), 30)
        second = asyncio.create_task(
            rag.insert_content_list(content, "two.pdf", doc_id="doc-b")
        )
        await asyncio.sleep(1)
        extract.set()
        for caption in captions:
            await asyncio.wait_for(caption.wait(), 20)
        for name, task in (("one.pdf", first), ("two.pdf", second)):
            assert rag.cancel_document(name) is True
            with pytest.raises(DocumentCancelledError):
                await asyncio.wait_for(task, 30)

        llm.state.gates.clear()
        await rag.insert_content_list(text("gamma"), "c.pdf", doc_id="doc-c")
        assert await rag.lightrag.doc_status.get_by_id("doc-b") is None
        assert not await has_node(rag, "ALPHA")
    finally:
        extract.set()
        await close(rag)


@pytest.mark.asyncio
@pytest.mark.parametrize("shared_text", [False, True])
async def test_cancelled_retry_of_a_failed_document_stays_cancelled(
    rag, llm, shared_text
):
    async def broken(prompt, system_prompt=None, **kwargs):
        if "entity_info" in prompt:
            raise RuntimeError("caption model down")
        return await llm(prompt, system_prompt, **kwargs)

    rag.llm_model_func = broken
    content = text("beta") + [TABLE]
    try:
        if shared_text:
            await rag.insert_content_list(text("beta"), "a.pdf", doc_id="doc-a")
        with pytest.raises(Exception, match="multimodal"):
            await rag.insert_content_list(content, "b.pdf", doc_id="doc-b")
        for processor in rag.modal_processors.values():
            processor.modal_caption_func = llm
        started, _release = llm.state.gate("caption")
        retry = asyncio.create_task(
            rag.insert_content_list(content, "b.pdf", doc_id="doc-b")
        )
        await asyncio.wait_for(started.wait(), 30)
        assert rag.cancel_document("doc-b") is True
        with pytest.raises(DocumentCancelledError):
            await asyncio.wait_for(retry, 30)

        await rag.insert_content_list(text("gamma"), "c.pdf", doc_id="doc-c")
        await assert_still_cancelled(rag, "doc-b")
        if shared_text:
            await assert_chunks_belong_to(rag, "doc-a")
            result = await rag.lightrag.aquery_data(
                "beta", QueryParam(mode="naive", enable_rerank=False)
            )
            sources = {ref["file_path"] for ref in result["data"]["references"]}
            assert "a.pdf" in sources
            assert "b.pdf" not in sources
        else:
            assert await chunk_count(rag, "doc-b") >= 1  # what was indexed stays
    finally:
        await close(rag)


@pytest.mark.asyncio
async def test_cancelling_two_documents_that_share_text_leaves_no_orphan(rag, llm):
    started, _release = llm.state.gate("caption")
    other_table = {**TABLE, "table_body": "c | d\n3 | 4"}
    try:
        b = asyncio.create_task(
            rag.insert_content_list(text("alpha") + [TABLE], "b.pdf", doc_id="doc-b")
        )
        await asyncio.wait_for(started.wait(), 30)
        c = asyncio.create_task(
            rag.insert_content_list(
                text("alpha") + [other_table], "c.pdf", doc_id="doc-c"
            )
        )
        await asyncio.sleep(1.5)
        shared = (await rag.lightrag.doc_status.get_by_id("doc-b"))["chunks_list"]
        assert rag.cancel_document("doc-b") is True
        assert rag.cancel_document("doc-c") is True
        await asyncio.gather(b, c, return_exceptions=True)
        for chunk_id in shared:
            assert await rag.lightrag.text_chunks.get_by_id(chunk_id) is None
            assert await rag.lightrag.chunks_vdb.get_by_id(chunk_id) is None
    finally:
        await close(rag)


@pytest.mark.asyncio
async def test_cancel_during_embedding_keeps_shared_chunk_ownership(
    tmp_path, monkeypatch, llm
):
    started, release, armed = asyncio.Event(), asyncio.Event(), []
    real_embed = embed

    async def slow_embed(texts):
        if armed and any("alpha company" in value for value in texts):
            armed.clear()
            started.set()
            await release.wait()
        return await real_embed(texts)

    monkeypatch.setitem(globals(), "embed", slow_embed)
    rag = make_rag(tmp_path, monkeypatch, llm, f"controls-{uuid.uuid4().hex}")
    extracting, extract = llm.state.gate("beta")
    try:
        await rag.insert_content_list(text("alpha"), "a.pdf", doc_id="doc-a")
        armed.append(True)
        c = asyncio.create_task(
            rag.insert_content_list(text("beta"), "c.pdf", doc_id="doc-c")
        )
        await asyncio.wait_for(extracting.wait(), 30)
        b = asyncio.create_task(  # queued: the run busy with C will process it
            rag.insert_content_list(text("alpha") + [TABLE], "b.pdf", doc_id="doc-b")
        )
        await asyncio.sleep(1)
        extract.set()
        await asyncio.wait_for(started.wait(), 30)  # B is embedding its chunk
        assert rag.cancel_document("doc-b") is True
        with pytest.raises(DocumentCancelledError):
            await asyncio.wait_for(b, 30)
        release.set()
        await asyncio.wait_for(c, 30)
        await asyncio.sleep(1)
        await assert_still_cancelled(rag, "doc-b")
        await assert_chunks_belong_to(rag, "doc-a")
    finally:
        extract.set()
        release.set()
        await close(rag)


@pytest.mark.asyncio
async def test_sealed_document_is_not_extracted_if_its_content_survives(
    rag, llm, monkeypatch
):
    try:
        await rag._ensure_lightrag_initialized()

        async def unavailable(*args, **kwargs):
            raise RuntimeError("delete unavailable")

        monkeypatch.setattr(rag.lightrag.full_docs, "delete", unavailable)
        await cancel_while_deletion_is_refused(rag, llm)
        llm.state.gates.clear()
        rag.lightrag._raganything_document_controls.kept.clear()  # as after a restart

        await rag.insert_content_list(text("gamma"), "c.pdf", doc_id="doc-c")
        await assert_still_cancelled(rag, "doc-b")
        assert not await has_node(rag, "BETA")
    finally:
        await close(rag)


@pytest.mark.asyncio
async def test_a_later_submission_does_not_forget_the_delivered_document(rag, llm):
    captions = [asyncio.Event() for _ in range(3)]
    seen = []

    async def call(prompt, system_prompt=None, **kwargs):
        if "entity_info" in prompt:
            number = len(seen)
            seen.append(prompt)
            if number < len(captions):
                captions[number].set()
            if number != 1:  # only the second submission gets an answer
                await asyncio.Event().wait()
        return await llm(prompt, system_prompt, **kwargs)

    rag.llm_model_func = call
    content = text("alpha") + [TABLE]

    def submit(name, **kwargs):
        return asyncio.create_task(
            rag.insert_content_list(content, name, doc_id="doc-b", **kwargs)
        )

    try:
        first = submit("z.pdf")
        await asyncio.wait_for(captions[0].wait(), 30)
        await asyncio.wait_for(submit("x.pdf"), 30)
        third = submit("y.pdf", force_multimodal_reprocess=True)
        await asyncio.wait_for(captions[2].wait(), 30)
        for name, task in (("z.pdf", first), ("y.pdf", third)):
            assert rag.cancel_document(name) is True
            with pytest.raises(DocumentCancelledError):
                await asyncio.wait_for(task, 30)

        record = await rag.lightrag.doc_status.get_by_id("doc-b")
        assert record["status"] == DocStatus.PROCESSED
        assert await has_node(rag, "ALPHA")
    finally:
        await close(rag)


@pytest.mark.asyncio
async def test_cancelling_a_duplicate_does_not_seal_the_running_insert(rag, llm):
    await rag._ensure_lightrag_initialized()
    started, release = llm.state.gate("beta")
    try:
        original = asyncio.create_task(
            rag.lightrag.ainsert(
                "The beta company sells widgets.",
                ids="doc-b",
                file_paths="orig.pdf",
            )
        )
        await asyncio.wait_for(started.wait(), 30)
        duplicate = asyncio.create_task(
            rag.insert_content_list(text("beta"), "again.pdf", doc_id="doc-b")
        )
        await asyncio.sleep(1)
        assert rag.cancel_document("again.pdf") is True
        with pytest.raises(DocumentCancelledError):
            await asyncio.wait_for(duplicate, 30)
        release.set()
        await asyncio.wait_for(original, 30)

        llm.state.gates.clear()
        await rag.insert_content_list(text("gamma"), "c.pdf", doc_id="doc-c")
        record = await rag.lightrag.doc_status.get_by_id("doc-b")
        assert record["status"] == DocStatus.PROCESSED
        assert await rag.lightrag.full_docs.get_by_id("doc-b")
        assert await has_node(rag, "BETA")
    finally:
        release.set()
        await close(rag)


@pytest.mark.asyncio
@pytest.mark.parametrize("broken", ["records", "listing"])
async def test_a_status_store_that_swallows_errors_deletes_nothing(
    rag, llm, monkeypatch, broken
):
    try:
        await rag._ensure_lightrag_initialized()
        status = rag.lightrag.doc_status

        # OpenSearch logs its own failures and answers with empty results.
        async def no_records(ids):
            return [None] * len(ids)

        async def no_listing(*args, **kwargs):
            return [], 0

        if broken == "records":
            monkeypatch.setattr(status, "get_by_ids", no_records)
        else:
            monkeypatch.setattr(status, "get_docs_paginated", no_listing)
        await cancel_shared_text_document(rag, llm)

        await assert_still_cancelled(rag, "doc-b")
        assert (await rag.adelete_by_doc_id("doc-b"))["status"] == "failed"
        assert await chunk_count(rag, "doc-a") >= 1
    finally:
        await close(rag)


@pytest.mark.asyncio
@pytest.mark.parametrize("deleted, survivor", [("doc-b", "doc-a"), ("doc-a", "doc-b")])
async def test_deleting_one_document_preserves_shared_text(rag, deleted, survivor):
    try:
        await rag.insert_content_list(text("alpha"), "a.pdf", doc_id="doc-a")
        await rag.insert_content_list(text("alpha") + [TABLE], "b.pdf", doc_id="doc-b")
        store = rag.lightrag.doc_status
        first = (await store.get_by_id("doc-a"))["chunks_list"]
        second = (await store.get_by_id("doc-b"))["chunks_list"]
        shared = set(first).intersection(second)
        assert shared
        assert (await rag.adelete_by_doc_id(deleted))["status"] == "success"
        assert await store.get_by_id(deleted) is None
        assert await rag.lightrag.full_entities.get_by_id(deleted) is None
        assert await rag.lightrag.full_relations.get_by_id(deleted) is None
        await assert_chunks_belong_to(rag, survivor)
        assert (await rag.adelete_by_doc_id(survivor))["status"] == "success"
        for chunk_id in shared:
            assert await rag.lightrag.text_chunks.get_by_id(chunk_id) is None
            assert await rag.lightrag.chunks_vdb.get_by_id(chunk_id) is None
    finally:
        await close(rag)


@pytest.mark.asyncio
async def test_refused_deletion_keeps_shared_links_for_retry(rag, monkeypatch):
    try:
        await rag.insert_content_list(text("alpha"), "a.pdf", doc_id="doc-a")
        await rag.insert_content_list(text("alpha") + [TABLE], "b.pdf", doc_id="doc-b")
        store = rag.lightrag.doc_status
        before = await store.get_by_id("doc-b")

        async def busy(*args, **kwargs):
            return {"status": "not_allowed", "message": "busy"}

        with monkeypatch.context() as patch:
            patch.setattr(rag.lightrag, "adelete_by_doc_id", busy)
            assert (await rag.adelete_by_doc_id("doc-b"))["status"] == "not_allowed"

        after = await store.get_by_id("doc-b")
        assert after["chunks_list"] == before["chunks_list"]
        assert after["chunks_count"] == before["chunks_count"]
        assert (await rag.adelete_by_doc_id("doc-a"))["status"] == "success"
        await assert_chunks_belong_to(rag, "doc-b")
    finally:
        await close(rag)


@pytest.mark.asyncio
async def test_deletion_requires_a_complete_list_of_chunk_owners(rag, monkeypatch):
    try:
        await rag.insert_content_list(text("alpha"), "a.pdf", doc_id="doc-a")
        await rag.insert_content_list(text("alpha") + [TABLE], "b.pdf", doc_id="doc-b")

        async def unavailable(*args, **kwargs):
            raise RuntimeError("status listing unavailable")

        monkeypatch.setattr(rag.lightrag.doc_status, "get_docs_paginated", unavailable)
        assert (await rag.adelete_by_doc_id("doc-b"))["status"] == "failed"
        assert await chunk_count(rag, "doc-a") >= 1
        assert await chunk_count(rag, "doc-b") >= 1
    finally:
        await close(rag)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "deleted, expected_path", [("doc-a", "b.pdf"), ("doc-b", "a.pdf")]
)
async def test_shared_graph_sources_survive_deletion_and_restart(
    tmp_path, monkeypatch, deleted, expected_path
):
    from lightrag.utils import compute_mdhash_id

    async def extract_pair(prompt, **kwargs):
        return (
            "entity<|#|>ALPHA<|#|>organization<|#|>Alpha company.\n"
            "entity<|#|>BETA<|#|>organization<|#|>Beta company.\n"
            "relation<|#|>ALPHA<|#|>BETA<|#|>sales<|#|>Alpha sells to Beta.\n"
            "<|COMPLETE|>"
        )

    workspace = f"shared-{uuid.uuid4().hex}"
    rag = make_rag(tmp_path, monkeypatch, extract_pair, workspace)
    try:
        for key in ("a", "b"):
            await rag.insert_content_list(
                text("alpha"), f"{key}.pdf", doc_id=f"doc-{key}"
            )
        assert (await rag.adelete_by_doc_id(deleted))["status"] == "success"
        await close(rag)
        rag = make_rag(tmp_path, monkeypatch, extract_pair, workspace)
        await rag._ensure_lightrag_initialized()
        db = rag.lightrag
        graph = db.chunk_entity_relation_graph
        ent_id = compute_mdhash_id("ALPHA", prefix="ent-")
        rel_id = compute_mdhash_id("ALPHABETA", prefix="rel-")
        sources = [
            await graph.get_node("ALPHA"),
            await graph.get_edge("ALPHA", "BETA"),
            await db.entities_vdb.get_by_id(ent_id),
            await db.relationships_vdb.get_by_id(rel_id),
        ]
        assert [row["file_path"] for row in sources] == [expected_path] * 4
        survivor = "doc-b" if deleted == "doc-a" else "doc-a"
        assert (await rag.adelete_by_doc_id(survivor))["status"] == "success"
        assert not await graph.has_node("ALPHA")
        assert not await graph.has_edge("ALPHA", "BETA")
        assert not await db.entities_vdb.get_by_id(ent_id)
        assert not await db.relationships_vdb.get_by_id(rel_id)
    finally:
        await close(rag)


@pytest.mark.asyncio
async def test_shared_text_source_refresh_can_be_retried(rag, monkeypatch):
    from lightrag.constants import GRAPH_FIELD_SEP

    try:
        for key in ("a", "b", "c"):
            await rag.insert_content_list(
                text("alpha"), f"{key}.pdf", doc_id=f"doc-{key}"
            )

        async def unavailable(*args, **kwargs):
            raise RuntimeError("entity vector store unavailable")

        with monkeypatch.context() as failure:
            failure.setattr(rag.lightrag.entities_vdb, "upsert", unavailable)
            assert (await rag.adelete_by_doc_id("doc-a"))["status"] == "failed"
        assert await rag.lightrag.doc_status.get_by_id("doc-a") is None
        assert (await rag.adelete_by_doc_id("doc-a"))["status"] == "success"
        node = await rag.lightrag.chunk_entity_relation_graph.get_node("ALPHA")
        assert set(node["file_path"].split(GRAPH_FIELD_SEP)) == {"b.pdf", "c.pdf"}
        assert await rag.multimodal_status_cache.get_by_id("doc-a") is None
    finally:
        await close(rag)


@pytest.mark.asyncio
@pytest.mark.parametrize("deleted", ["doc-a", "doc-b"])
async def test_only_graph_owners_keep_shared_graph_sources(rag, deleted):
    try:
        await rag.insert_content_list(text("alpha"), "a.pdf", doc_id="doc-a")
        await rag.insert_content_list(
            text("alpha"), "b.pdf", doc_id="doc-b", extract_knowledge_graph=False
        )
        survivor = "doc-b" if deleted == "doc-a" else "doc-a"
        assert (await rag.adelete_by_doc_id(deleted))["status"] == "success"
        await assert_chunks_belong_to(rag, survivor)
        assert await has_node(rag, "ALPHA") == (survivor == "doc-a")
        assert (await rag.adelete_by_doc_id(survivor))["status"] == "success"
        assert not await has_node(rag, "ALPHA")
    finally:
        await close(rag)
