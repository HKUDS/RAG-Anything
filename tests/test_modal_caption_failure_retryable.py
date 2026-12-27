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
import wave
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


TRANSCRIPT = "Quarterly revenue in the North region was 42 million."


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["unavailable", "missing_model"])
async def test_asr_failure_fails_audio_document_and_retry_recovers(
    monkeypatch, tmp_path, failure
):
    monkeypatch.setattr(MineruParser, "check_installation", lambda self: True)
    asr_state = {"down": True}

    async def asr(audio_path):
        if asr_state["down"]:
            if failure == "missing_model":
                (tmp_path / "missing-model.bin").read_bytes()
            raise RuntimeError("503 Service Unavailable")
        return [{"start": 0.0, "end": 4.0, "text": TRANSCRIPT}]

    async def llm(prompt, system_prompt=None, **kwargs):
        return ""

    async def embeddings(texts):
        return np.ones((len(texts), 8), dtype=np.float32)

    audio = tmp_path / "meeting.wav"
    with wave.open(str(audio), "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", ""))
        wav.writeframes(b"\x00\x00" * 1600)
    rag = RAGAnything(
        config=RAGAnythingConfig(
            working_dir=str(tmp_path / "rag"),
            parser_output_dir=str(tmp_path / "out"),
            display_content_stats=False,
            enable_audio_processing=True,
        ),
        llm_model_func=llm,
        asr_model_func=asr,
        embedding_func=EmbeddingFunc(
            embedding_dim=8, max_token_size=8192, func=embeddings
        ),
        lightrag_kwargs={
            "workspace": f"asr-failure-{uuid.uuid4().hex}",
            "tokenizer": Tokenizer("bytes", ByteTokenizer()),
        },
    )
    content = [{"type": "audio", "audio_path": str(audio), "page_idx": 0}]
    try:
        with pytest.raises(RuntimeError, match="multimodal items"):
            await rag.insert_content_list(content, doc_id="audio-doc")

        record = await rag.lightrag.doc_status.get_by_id("audio-doc")
        assert record["status"] == DocStatus.FAILED
        assert not await rag.is_document_fully_processed("audio-doc")
        chunks = await rag.lightrag.text_chunks.get_by_ids(record["chunks_list"])
        assert not any(chunk and chunk.get("is_multimodal") for chunk in chunks)

        asr_state["down"] = False
        await rag.insert_content_list(content, doc_id="audio-doc")

        assert await rag.is_document_fully_processed("audio-doc")
        record = await rag.lightrag.doc_status.get_by_id("audio-doc")
        chunks = await rag.lightrag.text_chunks.get_by_ids(record["chunks_list"])
        assert any(TRANSCRIPT in chunk["content"] for chunk in chunks)
        assert not any("'type': " in chunk["content"] for chunk in chunks)
    finally:
        await _close(rag)


@pytest.mark.asyncio
async def test_missing_audio_source_keeps_fallback(tmp_path):
    from raganything.modalprocessors_audio import AudioModalProcessor

    asr = AsyncMock()
    processor = AudioModalProcessor(
        _lightrag_stub(), modal_caption_func=AsyncMock(), asr_func=asr
    )
    item = {"audio_path": str(tmp_path / "absent.wav")}
    sections = await processor.generate_chunk_sections(item, "audio")
    assert sections[0]["description"] == str(item)
    asr.assert_not_called()


def _video_processor(tmp_path, caption_func, asr_func):
    from raganything.modalprocessors_audio import AudioModalProcessor
    from raganything.modalprocessors_video import VideoModalProcessor

    stub = _lightrag_stub()
    processor = VideoModalProcessor(stub, modal_caption_func=caption_func)
    processor._audio_processor = AudioModalProcessor(
        stub, modal_caption_func=caption_func, asr_func=asr_func
    )
    processor._detect_scenes = lambda path: [(0.0, 10.0), (10.0, 20.0)]

    def extract_frame(path, timestamp):
        frame = tmp_path / f"frame_{timestamp}.jpg"
        frame.write_bytes(b"\xff\xd8\xff\xe0frame")
        return str(frame)

    def extract_track(path):
        track = tmp_path / "track.wav"
        track.write_bytes(b"RIFF\x00\x00\x00\x00WAVE")
        return str(track)

    processor._extract_frame_at = extract_frame
    processor._extract_audio_track = extract_track
    video = tmp_path / "demo.mp4"
    video.write_bytes(b"")
    return processor, {"type": "video", "video_path": str(video)}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "method", ["generate_chunk_sections", "generate_description_only"]
)
@pytest.mark.parametrize("failing", ["vision", "asr"])
async def test_video_model_failures_propagate_instead_of_indexing_partial_content(
    tmp_path, method, failing
):
    caption = AsyncMock(return_value="A presenter shows a revenue chart.")
    asr = AsyncMock(return_value=[{"start": 1.0, "end": 9.0, "text": TRANSCRIPT}])
    if failing == "vision":
        caption.side_effect = TimeoutError("vision model timed out")
    else:
        asr.side_effect = TimeoutError("ASR timed out")
    processor, item = _video_processor(tmp_path, caption, asr)

    with pytest.raises(modalprocessors.ModalCaptionError) as raised:
        await getattr(processor, method)(item, "video")

    assert isinstance(raised.value.__cause__, TimeoutError)
    # Temporary frames and the extracted track are still cleaned up.
    assert not list(tmp_path.glob("frame_*.jpg"))
    assert not (tmp_path / "track.wav").exists()


@pytest.mark.asyncio
async def test_video_sections_keep_both_channels_when_models_succeed(tmp_path):
    caption = AsyncMock(return_value="A presenter shows a revenue chart.")
    asr = AsyncMock(return_value=[{"start": 1.0, "end": 9.0, "text": TRANSCRIPT}])
    processor, item = _video_processor(tmp_path, caption, asr)

    sections = await processor.generate_chunk_sections(item, "video")

    text = "\n".join(section["description"] for section in sections)
    assert "A presenter shows a revenue chart." in text
    assert TRANSCRIPT in text
