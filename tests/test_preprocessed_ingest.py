import asyncio
import json
from unittest.mock import AsyncMock, patch

import pytest

from raganything.config import RAGAnythingConfig
from raganything.raganything import RAGAnything


@pytest.fixture
def temp_mineru_output(tmp_path):
    """Create a mock MinerU output directory structure."""
    doc_dir = tmp_path / "sample_doc"
    doc_dir.mkdir()

    content_list = [
        {
            "type": "text",
            "text": "This is preprocessed document content.",
            "page_idx": 0,
        },
        {
            "type": "image",
            "img_path": "images/test.jpg",
            "image_caption": ["Test image"],
            "page_idx": 1,
        },
    ]
    json_path = doc_dir / "sample_doc_content_list.json"
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(content_list, f)

    md_path = doc_dir / "sample_doc.md"
    md_path.write_text("# Sample Document\n\nThis is markdown text.", encoding="utf-8")

    images_dir = doc_dir / "images"
    images_dir.mkdir()
    (images_dir / "test.jpg").write_bytes(b"dummy image bytes")

    return doc_dir


@pytest.fixture
def temp_batch_mineru_dir(tmp_path):
    """Create a mock batch MinerU output directory with multiple document subfolders."""
    base_dir = tmp_path / "batch_docs"
    base_dir.mkdir()

    for name in ["doc_alpha", "doc_beta"]:
        doc_dir = base_dir / name
        doc_dir.mkdir()
        content_list = [{"type": "text", "text": f"Content for {name}", "page_idx": 0}]
        with open(doc_dir / f"{name}_content_list.json", "w", encoding="utf-8") as f:
            json.dump(content_list, f)
        (doc_dir / f"{name}.md").write_text(f"# {name}", encoding="utf-8")

    return base_dir


@pytest.mark.asyncio
async def test_process_preprocessed_output_success(temp_mineru_output):
    """Test process_preprocessed_output successfully reads preprocessed output and inserts it."""
    config = RAGAnythingConfig(
        working_dir=str(temp_mineru_output.parent / "rag_storage"),
        enable_image_processing=False,
        enable_table_processing=False,
        enable_equation_processing=False,
    )

    rag = RAGAnything(
        config=config,
        llm_model_func=AsyncMock(return_value="mock answer"),
        embedding_func=AsyncMock(return_value=[0.1] * 1536),
    )

    with (
        patch.object(
            rag, "insert_content_list", new=AsyncMock(return_value="doc-test-123")
        ) as mock_insert,
        patch("raganything.parser.MineruParser._run_mineru_command") as mock_run_cmd,
    ):
        content_list, doc_id = await rag.process_preprocessed_output(
            output_dir=temp_mineru_output,
            file_stem="sample_doc",
        )

        assert len(content_list) == 2
        assert content_list[0]["text"] == "This is preprocessed document content."
        assert doc_id is not None
        mock_insert.assert_awaited_once()
        # Verify parser command was never invoked
        mock_run_cmd.assert_not_called()


@pytest.mark.asyncio
async def test_process_preprocessed_output_auto_stem(temp_mineru_output):
    """Test process_preprocessed_output automatically detects file_stem if omitted."""
    config = RAGAnythingConfig(
        working_dir=str(temp_mineru_output.parent / "rag_storage"),
        enable_image_processing=False,
    )
    rag = RAGAnything(
        config=config,
        llm_model_func=AsyncMock(return_value="mock answer"),
        embedding_func=AsyncMock(return_value=[0.1] * 1536),
    )

    with patch.object(
        rag, "insert_content_list", new=AsyncMock(return_value="doc-auto-123")
    ):
        content_list, doc_id = await rag.process_preprocessed_output(
            output_dir=temp_mineru_output
        )
        assert len(content_list) == 2
        assert doc_id is not None


@pytest.mark.asyncio
async def test_process_preprocessed_output_not_found(tmp_path):
    """Test process_preprocessed_output raises FileNotFoundError for nonexistent dir."""
    config = RAGAnythingConfig(working_dir=str(tmp_path / "rag_storage"))
    rag = RAGAnything(config=config)

    with pytest.raises(FileNotFoundError, match="Output directory does not exist"):
        await rag.process_preprocessed_output(output_dir=tmp_path / "nonexistent_dir")


@pytest.mark.asyncio
async def test_process_preprocessed_directory_batch(temp_batch_mineru_dir):
    """Test process_preprocessed_directory ingests all document folders in a directory."""
    config = RAGAnythingConfig(
        working_dir=str(temp_batch_mineru_dir.parent / "rag_storage"),
        enable_image_processing=False,
    )
    rag = RAGAnything(
        config=config,
        llm_model_func=AsyncMock(return_value="mock answer"),
        embedding_func=AsyncMock(return_value=[0.1] * 1536),
    )

    with patch.object(
        rag, "insert_content_list", new=AsyncMock(return_value="doc-batch-id")
    ) as mock_insert:
        results = await rag.process_preprocessed_directory(
            base_dir=temp_batch_mineru_dir
        )

        assert len(results) == 2
        names = [name for name, _ in results]
        assert "doc_alpha" in names
        assert "doc_beta" in names
        assert mock_insert.await_count == 2


@pytest.mark.asyncio
async def test_process_preprocessed_directory_concurrency(temp_batch_mineru_dir):
    """Test process_preprocessed_directory works with bounded concurrency > 1."""
    config = RAGAnythingConfig(
        working_dir=str(temp_batch_mineru_dir.parent / "rag_storage"),
        enable_image_processing=False,
    )
    rag = RAGAnything(config=config)

    with patch.object(
        rag, "insert_content_list", new=AsyncMock(return_value="doc-batch-id")
    ) as mock_insert:
        results = await rag.process_preprocessed_directory(
            base_dir=temp_batch_mineru_dir,
            concurrency=2,
        )

        assert len(results) == 2
        assert mock_insert.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("continue_on_error", [False, True])
async def test_concurrent_preprocessed_batch_failure(
    temp_batch_mineru_dir, continue_on_error
):
    queued_doc = temp_batch_mineru_dir / "doc_gamma"
    queued_doc.mkdir()
    (queued_doc / "doc_gamma_content_list.json").write_text(
        json.dumps([{"type": "text", "text": "Queued document", "page_idx": 0}])
    )
    rag = RAGAnything(
        config=RAGAnythingConfig(
            working_dir=str(temp_batch_mineru_dir.parent / "rag_storage")
        )
    )
    started = []
    completed = []
    beta_started = asyncio.Event()
    finish_beta = asyncio.Event()
    beta_finished = asyncio.Event()
    alpha_failed = asyncio.Event()
    failure = RuntimeError("Simulated DB insertion error")

    async def insert(*, file_path, **kwargs):
        started.append(file_path)
        if file_path == "doc_alpha.pdf":
            await beta_started.wait()
            alpha_failed.set()
            raise failure
        if file_path == "doc_beta.pdf":
            beta_started.set()
            await finish_beta.wait()
            completed.append("beta")
            beta_finished.set()

    async def import_batch():
        try:
            return await rag.process_preprocessed_directory(
                temp_batch_mineru_dir,
                concurrency=2,
                continue_on_error=continue_on_error,
            )
        finally:
            completed.append("batch")

    with patch.object(rag, "insert_content_list", side_effect=insert):
        batch = asyncio.create_task(import_batch())
        try:
            await asyncio.wait_for(alpha_failed.wait(), timeout=5)
            # Let the batch observe the failure while beta is still blocked.
            await asyncio.sleep(0)
        finally:
            finish_beta.set()

        if continue_on_error:
            results = await batch
            assert [name for name, _ in results] == ["doc_beta", "doc_gamma"]
            assert started == ["doc_alpha.pdf", "doc_beta.pdf", "doc_gamma.pdf"]
        else:
            with pytest.raises(RuntimeError) as caught:
                await batch
            await asyncio.wait_for(beta_finished.wait(), timeout=5)
            assert caught.value is failure
            assert (completed, started) == (
                ["beta", "batch"],
                ["doc_alpha.pdf", "doc_beta.pdf"],
            )


@pytest.mark.asyncio
async def test_process_preprocessed_directory_error_resilience(temp_batch_mineru_dir):
    """Test process_preprocessed_directory with continue_on_error isolates failures."""
    config = RAGAnythingConfig(
        working_dir=str(temp_batch_mineru_dir.parent / "rag_storage"),
        enable_image_processing=False,
    )
    rag = RAGAnything(config=config)

    # Simulate failure on the second document
    with patch.object(
        rag,
        "insert_content_list",
        side_effect=[None, RuntimeError("Simulated DB insertion error")],
    ):
        # Without continue_on_error, it should raise the exception
        with pytest.raises(RuntimeError, match="Simulated DB insertion error"):
            await rag.process_preprocessed_directory(
                base_dir=temp_batch_mineru_dir,
                continue_on_error=False,
            )

    # With continue_on_error=True, it should successfully ingest the first doc and return it
    with patch.object(
        rag,
        "insert_content_list",
        side_effect=[None, RuntimeError("Simulated DB insertion error")],
    ):
        results = await rag.process_preprocessed_directory(
            base_dir=temp_batch_mineru_dir,
            continue_on_error=True,
        )
        assert len(results) == 1
        assert results[0][0] == "doc_alpha"


@pytest.mark.asyncio
async def test_preprocessed_batch_skips_non_array_content(temp_batch_mineru_dir):
    invalid = temp_batch_mineru_dir / "doc_alpha" / "doc_alpha_content_list.json"
    invalid.write_text(json.dumps({"type": "text", "text": "lost"}), encoding="utf-8")
    config = RAGAnythingConfig(working_dir=str(temp_batch_mineru_dir.parent / "rag"))
    rag = RAGAnything(config=config)
    rag.insert_content_list = AsyncMock()

    results = await rag.process_preprocessed_directory(
        temp_batch_mineru_dir, continue_on_error=True
    )

    assert [name for name, _ in results] == ["doc_beta"]
    rag.insert_content_list.assert_awaited_once()


@pytest.mark.asyncio
async def test_ambiguous_bundle_requires_a_document_selection(tmp_path):
    for stem in ("one", "two"):
        (tmp_path / f"{stem}_content_list.json").write_text(
            json.dumps([{"type": "text", "text": stem}])
        )
    rag = RAGAnything(config=RAGAnythingConfig(working_dir=str(tmp_path / "rag")))
    rag.insert_content_list = AsyncMock()
    with pytest.raises(ValueError, match="Multiple documents"):
        await rag.process_preprocessed_output(tmp_path)
    rag.insert_content_list.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("generic", [False, True])
async def test_backend_directory_and_external_file_ownership(tmp_path, generic):
    bundle = tmp_path / "originals" / "sample" / "auto"
    bundle.mkdir(parents=True)
    name = "content_list.json" if generic else "sample_content_list.json"
    source = bundle / name
    source.write_text(json.dumps([{"type": "text", "text": "Imported facts"}]))
    rag = RAGAnything(config=RAGAnythingConfig(working_dir=str(tmp_path / "rag")))
    rag.insert_content_list = AsyncMock()
    content, doc_id = await rag.process_preprocessed_output(bundle.parent)
    assert content[0]["text"] == "Imported facts"
    assert doc_id not in getattr(rag, "_parsed_output_locations", {})
    assert source.is_file()


@pytest.mark.asyncio
async def test_preprocessed_ingest_always_uses_mineru_reader(temp_mineru_output):
    rag = RAGAnything(
        config=RAGAnythingConfig(working_dir=str(temp_mineru_output / "rag"))
    )
    rag.doc_parser = object()
    rag.insert_content_list = AsyncMock()
    content, _ = await rag.process_preprocessed_output(temp_mineru_output)
    assert content[0]["text"] == "This is preprocessed document content."
