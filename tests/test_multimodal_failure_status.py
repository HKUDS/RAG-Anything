"""Failed multimodal ingestion must remain visible and retryable."""

import asyncio
import atexit
import json
from unittest.mock import AsyncMock
import uuid

import numpy as np
import pytest
from lightrag.utils import EmbeddingFunc, Tokenizer

from raganything import RAGAnything, RAGAnythingConfig
from raganything.base import DocStatus
from raganything.callbacks import MetricsCallback
from raganything.parser import MineruParser


class ByteTokenizer:
    def encode(self, text):
        return list(text.encode("utf-8"))

    def decode(self, tokens):
        return bytes(tokens).decode("utf-8", errors="replace")


@pytest.mark.asyncio
async def test_modal_only_ingestion_does_not_read_an_unowned_markdown_file(
    ingestion, tmp_path
):
    rag, available = ingestion
    available["value"] = True
    output = tmp_path / "out"
    output.mkdir(exist_ok=True)
    (output / "full.md").write_text("OTHER DOCUMENT PRIVATE TEXT")
    content = [{"type": "table", "table_body": "North sales 42", "page_idx": 0}]
    rag.parse_document = AsyncMock(return_value=(content, "doc-only-table"))
    try:
        await rag.process_document_complete(
            str(tmp_path / "report.pdf"), output_dir=str(output)
        )
        record = await rag.lightrag.full_docs.get_by_id("doc-only-table")
        assert "OTHER DOCUMENT PRIVATE TEXT" not in str(record)
    finally:
        await close(rag)


async def llm(*args, **kwargs):
    return (
        json.dumps(
            {
                "detailed_description": "Recovered table description.",
                "entity_info": {
                    "entity_name": "Results",
                    "entity_type": "table",
                    "summary": "Results table.",
                },
            }
        )
        if "detailed_description" in str(args[0])
        else ""
    )


@pytest.fixture
def ingestion(monkeypatch, tmp_path):
    monkeypatch.setattr(MineruParser, "check_installation", lambda self: True)
    available = {"value": False, "fail_next": False, "reject": None}

    async def embeddings(texts):
        fail_next = available["fail_next"]
        available["fail_next"] = False
        if (
            not available["value"]
            or fail_next
            or (
                available["reject"]
                and any(available["reject"] in text for text in texts)
            )
        ):
            raise RuntimeError("embedding service unavailable")
        return np.ones((len(texts), 8), dtype=np.float32)

    rag = RAGAnything(
        config=RAGAnythingConfig(
            working_dir=str(tmp_path / "rag"),
            parser_output_dir=str(tmp_path / "out"),
            display_content_stats=False,
        ),
        llm_model_func=llm,
        embedding_func=EmbeddingFunc(
            embedding_dim=8, max_token_size=8192, func=embeddings
        ),
        lightrag_kwargs={
            "workspace": f"failure-{uuid.uuid4().hex}",
            "tokenizer": Tokenizer("bytes", ByteTokenizer()),
            "chunk_token_size": 512,
            "chunk_overlap_token_size": 16,
        },
    )
    return rag, available


async def close(rag):
    await rag.finalize_storages()
    atexit.unregister(rag.close)
    workers = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
    for task in workers:
        task.cancel()
    await asyncio.gather(*workers, return_exceptions=True)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "entry_point", ["insert_content_list", "process_document_complete"]
)
async def test_failed_embedding_is_not_completed_and_can_be_retried(
    ingestion, entry_point
):
    rag, available = ingestion
    try:
        content = [{"type": "table", "table_body": "| A | B |\n|---|---|\n|1|2|"}]
        rag.parse_document = AsyncMock(return_value=(content, "doc-table"))

        async def insert():
            method = getattr(rag, entry_point)
            source = content if entry_point == "insert_content_list" else "report.pdf"
            return await method(source, doc_id="doc-table")

        with pytest.raises(RuntimeError, match="multimodal"):
            await insert()

        record = await rag.lightrag.doc_status.get_by_id("doc-table")
        assert record["status"] == DocStatus.FAILED
        assert not await rag.is_document_fully_processed("doc-table")
        assert record["chunks_list"] == []

        # Only the external embedding service recovers. The actual processors,
        # chunk/vector writes and document bookkeeping run again on retry.
        available["value"] = True
        await insert()

        assert await rag.is_document_fully_processed("doc-table")
        record = await rag.lightrag.doc_status.get_by_id("doc-table")
        chunks = await rag.lightrag.text_chunks.get_by_ids(record["chunks_list"])
        assert any(
            "Recovered table description." in chunk["content"] for chunk in chunks
        )
    finally:
        await close(rag)


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["batch", "individual", "cached"])
async def test_failed_completion_write_is_not_reported_or_replayed_as_success(
    ingestion, path
):
    rag, available = ingestion
    available.update(value=True, fail_next=path == "individual")
    doc_id = "doc-commit"
    content = [{"type": "table", "table_body": "A stored table"}]
    rag.parse_document = AsyncMock(return_value=(content, doc_id))
    try:
        assert (await rag._ensure_lightrag_initialized())["success"]
        if path == "cached":
            await rag.process_document_complete("report.pdf", doc_id=doc_id)
        metrics = MetricsCallback()
        rag.callback_manager.register(metrics)
        status = rag.lightrag.doc_status
        upsert = status.upsert
        attempts = 0

        async def fail_first_commit(data):
            nonlocal attempts
            if data[doc_id]["status"] == DocStatus.PROCESSED:
                attempts += 1
                if attempts == 1:
                    raise OSError("completion write failed")
            await upsert(data)

        status.upsert = fail_first_commit
        with pytest.raises(OSError, match="completion write failed"):
            await rag.process_document_complete("report.pdf", doc_id=doc_id)

        assert attempts == 1
        assert metrics.metrics["documents_processed"] == 0
        assert metrics.metrics["documents_failed"] == 1
        assert metrics.metrics["total_multimodal_items"] == 0
        assert (await status.get_by_id(doc_id))["status"] == DocStatus.FAILED
        assert not await rag.is_document_fully_processed(doc_id)

        available["fail_next"] = path == "individual"
        await rag.process_document_complete("report.pdf", doc_id=doc_id)
        assert attempts == 2
        assert metrics.metrics["documents_processed"] == 1
        assert metrics.metrics["total_multimodal_items"] == (
            0 if path == "cached" else 1
        )
        assert await rag.is_document_fully_processed(doc_id)
    finally:
        await close(rag)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path",
    ["batch", "individual", "packed", "forced", "mixed", "automatic", "vector_saved"],
)
async def test_failed_chunk_registration_keeps_stored_chunks_deletable(ingestion, path):
    rag, available = ingestion
    available.update(value=True, fail_next=path == "individual")
    doc_id = "doc-links"
    automatic = path in ("automatic", "vector_saved")
    with_text = path == "mixed" or automatic
    if path == "packed":
        rag.config.multimodal_kg_extraction_mode = "packed"

    async def insert(body, force=False):
        content = [{"type": "table", "table_body": body}]
        if with_text:
            content.insert(0, {"type": "text", "text": "Annual report"})
        await rag.insert_content_list(
            content,
            doc_id=doc_id,
            force_multimodal_reprocess=force,
        )

    try:
        assert (await rag._ensure_lightrag_initialized())["success"]
        if path == "forced":
            await insert("Old table")
        status = rag.lightrag.doc_status
        upsert = status.upsert
        save = status.index_done_callback
        expected = 2 if with_text or path in ("packed", "forced") else 1
        rejected = []

        async def fail_save():
            status.index_done_callback = save
            return False

        async def fail_first_link_write(data):
            record = data.get(doc_id, {})
            ids = record.get("chunks_list", [])
            if (
                not rejected
                and len(ids) == expected
                and record["status"] == DocStatus.HANDLING
            ):
                rejected.extend(ids)
                if path == "forced":
                    # The write reached the store, but its flush failed.
                    await upsert(data)
                    status.index_done_callback = fail_save
                    return
                raise OSError("chunk link write failed")
            await upsert(data)

        status.upsert = fail_first_link_write
        fallback = AsyncMock(wraps=rag._process_multimodal_content_individual)
        rag._process_multimodal_content_individual = fallback
        with pytest.raises(RuntimeError, match="Failed to register multimodal chunks"):
            await insert("New table", force=path == "forced")

        assert fallback.await_count == (1 if path == "individual" else 0)
        failed = await rag.get_document_processing_status(doc_id)
        assert failed["status"] == DocStatus.FAILED
        assert not failed["multimodal_processed"]
        assert failed["chunks_list"] == rejected
        assert len(rejected) == expected

        if automatic:
            if path == "vector_saved":
                # After a restart only the vector backend may have saved the table.
                table_id = rejected[-1]
                await rag.lightrag.text_chunks.delete([table_id])
                assert await rag.lightrag.chunks_vdb.get_by_id(table_id)
            # Inserting an unrelated document retries the text but skips the table.
            await rag.insert_content_list(
                [{"type": "text", "text": "Another report"}], doc_id="doc-other"
            )
            current = await status.get_by_id(doc_id)
            assert set(rejected) <= set(current["chunks_list"])
            assert (await rag.adelete_by_doc_id(doc_id))["status"] == "success"
            assert not any(await rag.lightrag.text_chunks.get_by_ids(rejected))
            for cid in rejected:
                assert not await rag.lightrag.chunks_vdb.get_by_id(cid)
            assert await rag.is_document_fully_processed("doc-other")
            return

        if path == "mixed":
            # Retrying text replaces the index, and the same table can get a new caption.
            rag.modal_processors["table"].modal_caption_func = AsyncMock(
                return_value=(await llm("detailed_description")).replace(
                    "Recovered", "New"
                )
            )
        await insert("New table")
        assert await rag.is_document_fully_processed(doc_id)
        current = await status.get_by_id(doc_id)
        ids = current["chunks_list"]
        assert set(rejected) <= set(ids)
        assert (
            current["chunks_count"] == len(ids) == (3 if path == "mixed" else expected)
        )
        assert all(await rag.lightrag.text_chunks.get_by_ids(ids))
        assert (await rag.adelete_by_doc_id(doc_id))["status"] == "success"
        assert not any(await rag.lightrag.text_chunks.get_by_ids(ids))
    finally:
        await close(rag)


@pytest.mark.asyncio
async def test_text_retry_does_not_reclaim_another_documents_vector(ingestion):
    rag, available = ingestion
    available["value"] = True
    try:
        await rag._ensure_lightrag_initialized()
        db = rag.lightrag
        await db.chunks_vdb.upsert(
            {"chunk-moved": {"content": "Moved table", "full_doc_id": "doc-a"}}
        )
        await rag._upsert_doc_status(
            "doc-b",
            "b.pdf",
            status=DocStatus.FAILED,
            chunks_list=["chunk-moved"],
            chunks_count=1,
        )
        await rag._upsert_doc_status(
            "doc-b",
            "b.pdf",
            status=DocStatus.PROCESSING,
            chunks_list=["chunk-text"],
            chunks_count=1,
        )
        current = await db.doc_status.get_by_id("doc-b")
        assert current["chunks_list"] == ["chunk-text"]
        assert current["chunks_count"] == 1
    finally:
        await close(rag)


@pytest.mark.asyncio
@pytest.mark.parametrize("disabled_image", [False, True])
async def test_successful_individual_fallback_still_completes(
    ingestion, disabled_image
):
    rag, available = ingestion
    available.update(value=True, fail_next=True)
    content = [{"type": "table", "table_body": "A recovered table"}]
    if disabled_image:
        rag.config.enable_image_processing = False
        content.insert(0, {"type": "image", "img_path": "disabled.png"})
    try:
        await rag.insert_content_list(
            content,
            doc_id="doc-fallback",
        )
        assert await rag.is_document_fully_processed("doc-fallback")
        record = await rag.lightrag.doc_status.get_by_id("doc-fallback")
        assert len(record["chunks_list"]) == 1
    finally:
        await close(rag)


@pytest.mark.asyncio
@pytest.mark.parametrize("compatibility_cache", [False, True])
async def test_failed_force_reprocess_invalidates_old_completion(
    ingestion, compatibility_cache
):
    rag, available = ingestion
    available["value"] = True
    content = [{"type": "table", "table_body": "A previously completed table"}]
    try:
        assert (await rag._ensure_lightrag_initialized())["success"]
        if compatibility_cache:
            upsert = rag.lightrag.doc_status.upsert

            async def schema_compatible_upsert(data):
                if any("multimodal_processed" in record for record in data.values()):
                    raise ValueError("unsupported multimodal_processed field")
                await upsert(data)

            rag.lightrag.doc_status.upsert = schema_compatible_upsert

        await rag.insert_content_list(content, doc_id="doc-force")
        assert await rag.is_document_fully_processed("doc-force")

        available["value"] = False
        with pytest.raises(RuntimeError, match="multimodal"):
            await rag.insert_content_list(
                content, doc_id="doc-force", force_multimodal_reprocess=True
            )
        assert not await rag.is_document_fully_processed("doc-force")
        record = await rag.lightrag.doc_status.get_by_id("doc-force")
        assert record["status"] == DocStatus.FAILED
        assert not (await rag.get_document_processing_status("doc-force"))[
            "multimodal_processed"
        ]

        available["value"] = True
        # A normal retry must not trust completion from before the failed force.
        await rag.insert_content_list(content, doc_id="doc-force")
        assert await rag.is_document_fully_processed("doc-force")
        record = await rag.lightrag.doc_status.get_by_id("doc-force")
        assert record["error_msg"] == ""
    finally:
        await close(rag)


@pytest.mark.asyncio
@pytest.mark.parametrize("with_text", [False, True])
@pytest.mark.parametrize(
    "entry_point", ["insert_content_list", "process_document_complete"]
)
async def test_partial_fallback_keeps_stored_chunks_but_does_not_complete(
    ingestion, with_text, entry_point
):
    rag, available = ingestion
    available.update(value=True, reject="UNAVAILABLE")
    content = [
        {"type": "table", "table_body": "An available table"},
        {"type": "table", "table_body": "An UNAVAILABLE table"},
    ]
    if with_text:
        content.insert(0, {"type": "text", "text": "The report text."})
    rag.parse_document = AsyncMock(return_value=(content, "doc-partial"))

    async def insert():
        method = getattr(rag, entry_point)
        source = content if entry_point == "insert_content_list" else "report.pdf"
        return await method(source, doc_id="doc-partial")

    try:
        with pytest.raises(RuntimeError, match="1/2 multimodal items"):
            await insert()

        record = await rag.lightrag.doc_status.get_by_id("doc-partial")
        assert record["status"] == DocStatus.FAILED
        assert not await rag.is_document_fully_processed("doc-partial")
        chunks = await rag.lightrag.text_chunks.get_by_ids(record["chunks_list"])
        stored_before_retry = {
            chunk_id
            for chunk_id, chunk in zip(record["chunks_list"], chunks)
            if "An available table" in chunk["content"]
        }
        assert len(stored_before_retry) == 1
        assert any("An available table" in chunk["content"] for chunk in chunks)

        available["reject"] = None
        await insert()
        assert await rag.is_document_fully_processed("doc-partial")
        record = await rag.lightrag.doc_status.get_by_id("doc-partial")
        assert stored_before_retry <= set(record["chunks_list"])
        chunks = await rag.lightrag.text_chunks.get_by_ids(record["chunks_list"])
        assert any("An available table" in chunk["content"] for chunk in chunks)
        assert any("An UNAVAILABLE table" in chunk["content"] for chunk in chunks)
    finally:
        await close(rag)
