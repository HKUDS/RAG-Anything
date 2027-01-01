"""Tests for the AudioModalProcessor."""

from dataclasses import dataclass
from unittest.mock import AsyncMock, MagicMock

import pytest

from raganything.modalprocessors_audio import (
    AudioModalProcessor,
    audio_deps_available,
    is_audio_file,
)


@dataclass
class _FakeLightRAG:
    """Minimal dataclass stand-in for a LightRAG instance.

    ``BaseModalProcessor.__init__`` calls ``dataclasses.asdict`` on the lightrag
    object, which requires a real dataclass instance (a plain ``MagicMock``
    raises ``TypeError``). Only attribute access is exercised by these tests.
    """

    text_chunks: object = None
    chunks_vdb: object = None
    entities_vdb: object = None
    relationships_vdb: object = None
    chunk_entity_relation_graph: object = None
    embedding_func: object = None
    llm_model_func: object = None
    llm_response_cache: object = None
    tokenizer: object = None
    chunk_token_size: int = 1200


class TestIsAudioFile:
    """Test audio file detection."""

    def test_supported_extensions(self):
        assert is_audio_file("meeting.mp3")
        assert is_audio_file("recording.wav")
        assert is_audio_file("podcast.flac")
        assert is_audio_file("voice.m4a")
        assert is_audio_file("music.ogg")
        assert is_audio_file("/path/to/file.WAV")  # case insensitive
        assert is_audio_file("call.aac")
        assert is_audio_file("audio.opus")

    def test_unsupported_extensions(self):
        assert not is_audio_file("document.pdf")
        assert not is_audio_file("image.png")
        assert not is_audio_file("video.mp4")
        assert not is_audio_file("text.txt")
        assert not is_audio_file("no_extension")


class TestAudioModalProcessorInit:
    """Test AudioModalProcessor initialization."""

    def test_default_init(self):
        lightrag = _FakeLightRAG()
        caption_func = AsyncMock()

        processor = AudioModalProcessor(
            lightrag=lightrag,
            modal_caption_func=caption_func,
        )
        assert processor.whisper_model_name == "base"
        assert processor.whisper_device == "auto"
        assert processor.language is None

    def test_custom_model(self):
        lightrag = _FakeLightRAG()
        caption_func = AsyncMock()

        processor = AudioModalProcessor(
            lightrag=lightrag,
            modal_caption_func=caption_func,
            whisper_model="large-v3",
            language="zh",
        )
        assert processor.whisper_model_name == "large-v3"
        assert processor.language == "zh"

    def test_env_override(self, monkeypatch):
        monkeypatch.setenv("WHISPER_MODEL", "medium")
        monkeypatch.setenv("WHISPER_LANGUAGE", "en")

        lightrag = _FakeLightRAG()
        caption_func = AsyncMock()

        processor = AudioModalProcessor(
            lightrag=lightrag,
            modal_caption_func=caption_func,
        )
        assert processor.whisper_model_name == "medium"
        assert processor.language == "en"


def test_transcribe_discards_empty_segments(tmp_path):
    audio_path = tmp_path / "synthetic.wav"
    audio_path.write_bytes(b"")
    processor = AudioModalProcessor(
        lightrag=_FakeLightRAG(),
        modal_caption_func=AsyncMock(),
    )
    processor._whisper_model = MagicMock()
    processor._whisper_model.transcribe.return_value = (
        iter(
            [
                MagicMock(start=0, end=1, text="   "),
                MagicMock(start=1, end=2, text="Ok"),
            ]
        ),
        MagicMock(language="en", duration=2.0),
    )

    assert processor.transcribe(str(audio_path)) == [
        {"start": 1, "end": 2, "text": "Ok"}
    ]


class TestFormatTimestamp:
    """Test timestamp formatting."""

    def setup_method(self):
        lightrag = _FakeLightRAG()
        self.processor = AudioModalProcessor(
            lightrag=lightrag,
            modal_caption_func=AsyncMock(),
        )

    def test_seconds_only(self):
        assert self.processor._format_timestamp(45) == "0:45"

    def test_minutes_and_seconds(self):
        assert self.processor._format_timestamp(125) == "2:05"

    def test_hours(self):
        assert self.processor._format_timestamp(3661) == "1:01:01"

    def test_zero(self):
        assert self.processor._format_timestamp(0) == "0:00"


class TestSegmentsToText:
    """Test segment formatting."""

    def setup_method(self):
        lightrag = _FakeLightRAG()
        self.processor = AudioModalProcessor(
            lightrag=lightrag,
            modal_caption_func=AsyncMock(),
        )

    def test_single_segment(self):
        segments = [{"start": 0, "end": 30, "text": "Hello world"}]
        result = self.processor._segments_to_text(segments)
        assert result == "[0:00-0:30] Hello world"

    def test_multiple_segments(self):
        segments = [
            {"start": 0, "end": 30, "text": "First segment"},
            {"start": 30, "end": 65, "text": "Second segment"},
        ]
        result = self.processor._segments_to_text(segments)
        assert "[0:00-0:30] First segment" in result
        assert "[0:30-1:05] Second segment" in result

    def test_empty_segments(self):
        result = self.processor._segments_to_text([])
        assert result == ""


@pytest.mark.asyncio
class TestGenerateDescriptionOnly:
    """Test the generate_description_only method."""

    async def test_file_not_found(self):
        lightrag = _FakeLightRAG()
        processor = AudioModalProcessor(
            lightrag=lightrag,
            modal_caption_func=AsyncMock(),
        )

        # Should return fallback on missing file
        result, entity_info = await processor.generate_description_only(
            {"audio_path": "/nonexistent/file.mp3"},
            "audio",
        )
        assert entity_info["entity_type"] == "audio"

    async def test_with_dict_content(self):
        lightrag = _FakeLightRAG()
        processor = AudioModalProcessor(
            lightrag=lightrag,
            modal_caption_func=AsyncMock(),
        )

        # Mock transcribe to avoid needing actual audio
        mock_segments = [
            {"start": 0, "end": 10, "text": "This is a test transcription"},
            {"start": 10, "end": 20, "text": "Second part of the audio"},
        ]
        processor.transcribe = MagicMock(return_value=mock_segments)

        result, entity_info = await processor.generate_description_only(
            {"audio_path": "/tmp/test.mp3"},
            "audio",
        )

        assert "[0:00-0:10] This is a test transcription" in result
        assert "[0:10-0:20] Second part of the audio" in result
        assert entity_info["entity_type"] == "audio"
        assert "audio_test" in entity_info["entity_name"]

    async def test_with_string_content(self):
        lightrag = _FakeLightRAG()
        processor = AudioModalProcessor(
            lightrag=lightrag,
            modal_caption_func=AsyncMock(),
        )

        mock_segments = [{"start": 0, "end": 5, "text": "Hello"}]
        processor.transcribe = MagicMock(return_value=mock_segments)

        # Pass path as string directly
        result, entity_info = await processor.generate_description_only(
            "/tmp/test.mp3",
            "audio",
        )
        assert "[0:00-0:05] Hello" in result


class TestGroupSegmentsByTokens:
    """Test token-bounded grouping of transcription segments."""

    def _processor(self, chunk_token_size=1200):
        lightrag = _FakeLightRAG(chunk_token_size=chunk_token_size)
        return AudioModalProcessor(lightrag=lightrag, modal_caption_func=AsyncMock())

    def test_empty(self):
        assert self._processor()._group_segments_by_tokens([]) == []

    def test_single_window_under_budget(self):
        processor = self._processor(chunk_token_size=1000)
        segs = [
            {"start": 0, "end": 5, "text": "short one"},
            {"start": 5, "end": 10, "text": "short two"},
        ]
        windows = processor._group_segments_by_tokens(segs)
        assert len(windows) == 1
        assert len(windows[0]) == 2

    def test_splits_when_over_budget(self):
        # No tokenizer -> ~len/4 tokens; ~200 chars => ~50 tokens each.
        processor = self._processor(chunk_token_size=50)
        long_text = "word " * 40  # 200 chars
        segs = [{"start": i, "end": i + 1, "text": long_text} for i in range(4)]
        windows = processor._group_segments_by_tokens(segs)
        assert len(windows) == 4  # each segment lands in its own window

    def test_oversized_single_segment_is_split_within_its_time_range(self):
        # No tokenizer -> ~len/4 tokens, so 400 chars are ~100 tokens.
        processor = self._processor(chunk_token_size=10)
        segs = [{"start": 0, "end": 5, "text": "x" * 400}]
        windows = processor._group_segments_by_tokens(segs)
        assert len(windows) == 10
        pieces = [seg for window in windows for seg in window]
        assert "".join(seg["text"] for seg in pieces) == "x" * 400
        assert all((seg["start"], seg["end"]) == (0, 5) for seg in pieces)
        assert all(processor._count_tokens(seg["text"]) <= 10 for seg in pieces)

    def test_oversized_segment_is_cut_between_words(self):
        processor = self._processor(chunk_token_size=50)
        words = [f"word{i:03d}" for i in range(300)]
        segs = [{"start": 0, "end": 0, "text": " ".join(words)}]
        windows = processor._group_segments_by_tokens(segs)
        assert len(windows) > 1
        texts = [seg["text"] for window in windows for seg in window]
        assert all(processor._count_tokens(text) <= 50 for text in texts)
        # Every word survives, whole and in order.
        assert " ".join(texts).split() == words

    def test_oversized_cjk_segment_without_spaces_is_split(self):
        processor = self._processor(chunk_token_size=20)
        text = "季度收入增长了百分之二十三" * 40
        windows = processor._group_segments_by_tokens(
            [{"start": 3, "end": 9, "text": text}]
        )
        texts = [seg["text"] for window in windows for seg in window]
        assert len(texts) > 1
        assert "".join(texts) == text
        assert all(processor._count_tokens(t) <= 20 for t in texts)


@pytest.mark.asyncio
class TestAudioChunkSections:
    """Test the 1->N generate_chunk_sections for audio."""

    async def test_short_audio_single_section(self):
        processor = AudioModalProcessor(
            lightrag=_FakeLightRAG(), modal_caption_func=AsyncMock()
        )
        processor.transcribe = MagicMock(
            return_value=[{"start": 0, "end": 5, "text": "Hello world"}]
        )
        sections = await processor.generate_chunk_sections(
            {"audio_path": "a.mp3"}, "audio"
        )
        assert len(sections) == 1
        assert sections[0]["window_meta"] is None
        assert sections[0]["entity_info"]["entity_name"] == "audio_a"

    async def test_long_audio_multiple_sections(self):
        processor = AudioModalProcessor(
            lightrag=_FakeLightRAG(chunk_token_size=50),
            modal_caption_func=AsyncMock(),
        )
        long_text = "word " * 40
        processor.transcribe = MagicMock(
            return_value=[
                {"start": i * 10, "end": i * 10 + 9, "text": long_text}
                for i in range(3)
            ]
        )
        sections = await processor.generate_chunk_sections(
            {"audio_path": "meeting.mp3"}, "audio"
        )
        assert len(sections) == 3
        # Ordered part metadata + unique entity names
        assert [s["window_meta"]["part"] for s in sections] == [1, 2, 3]
        assert all(s["window_meta"]["total"] == 3 for s in sections)
        names = [s["entity_info"]["entity_name"] for s in sections]
        assert names == [
            "audio_meeting_part1",
            "audio_meeting_part2",
            "audio_meeting_part3",
        ]


class _WordTokenizer:
    """One token per whitespace-separated word."""

    def encode(self, text):
        return text.split()

    def decode(self, tokens):
        return " ".join(tokens)


@pytest.mark.asyncio
async def test_plain_text_transcript_is_split_into_budgeted_sections(tmp_path):
    """A custom ASR function may return the whole transcript as a string.

    It reaches the grouping as one segment covering the recording; it must
    still be split so no chunk exceeds LightRAG's chunk_token_size.
    """
    audio = tmp_path / "earnings_call.mp3"
    audio.write_bytes(b"fake audio")
    sentences = [f"Sentence {i} discusses quarterly revenue." for i in range(600)]
    transcript = " ".join(sentences)  # 3000 words

    processor = AudioModalProcessor(
        lightrag=_FakeLightRAG(tokenizer=_WordTokenizer(), chunk_token_size=200),
        modal_caption_func=AsyncMock(),
        asr_func=lambda audio_path: transcript,
    )
    sections = await processor.generate_chunk_sections(
        {"audio_path": str(audio)}, "audio"
    )

    assert len(sections) >= 15
    tokenizer = _WordTokenizer()
    for section in sections:
        # Plus one token for the "[0:00-0:00]" timestamp prefix.
        assert len(tokenizer.encode(section["description"])) <= 200 + 1
    assert [s["window_meta"]["part"] for s in sections] == list(
        range(1, len(sections) + 1)
    )
    spoken = " ".join(s["description"].removeprefix("[0:00-0:00] ") for s in sections)
    assert spoken.split() == transcript.split()


class TestAudioDepsAvailable:
    """Test optional-dependency detection."""

    def test_returns_false_when_missing(self, monkeypatch):
        monkeypatch.delenv("ASR_MODE", raising=False)
        monkeypatch.setattr(
            "raganything.modalprocessors_audio.importlib.util.find_spec",
            lambda name: None,
        )
        assert audio_deps_available() is False

    def test_returns_true_when_present(self, monkeypatch):
        monkeypatch.delenv("ASR_MODE", raising=False)
        monkeypatch.setattr(
            "raganything.modalprocessors_audio.importlib.util.find_spec",
            lambda name: object(),
        )
        assert audio_deps_available() is True

    def test_online_and_custom_do_not_require_faster_whisper(self, monkeypatch):
        monkeypatch.setattr(
            "raganything.modalprocessors_audio.importlib.util.find_spec",
            lambda name: None,
        )
        assert audio_deps_available(asr_mode="online") is True
        assert audio_deps_available(asr_mode="custom", asr_func=lambda p: []) is True
        assert audio_deps_available(asr_func=lambda p: []) is True


class TestASRArchitectureModes:
    """Test local, online, and custom ASR architecture modes (#466)."""

    def test_invalid_asr_mode_raises(self):
        with pytest.raises(ValueError, match="Unsupported asr_mode"):
            AudioModalProcessor(
                lightrag=_FakeLightRAG(),
                modal_caption_func=AsyncMock(),
                asr_mode="invalid_mode",
            )

    def test_custom_mode_without_callable_raises(self):
        with pytest.raises(ValueError, match="asr_func must be a callable"):
            AudioModalProcessor(
                lightrag=_FakeLightRAG(),
                modal_caption_func=AsyncMock(),
                asr_mode="custom",
                asr_func=None,
            )

    def test_providing_asr_func_defaults_to_custom_mode(self):
        processor = AudioModalProcessor(
            lightrag=_FakeLightRAG(),
            modal_caption_func=AsyncMock(),
            asr_func=lambda path: [{"start": 0.0, "end": 1.0, "text": "hi"}],
        )
        assert processor.asr_mode == "custom"

    def test_online_mode_missing_api_key_raises(self, tmp_path, monkeypatch):
        monkeypatch.delenv("ASR_API_KEY", raising=False)
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        audio_path = tmp_path / "sample.mp3"
        audio_path.write_bytes(b"fake-audio")

        processor = AudioModalProcessor(
            lightrag=_FakeLightRAG(),
            modal_caption_func=AsyncMock(),
            asr_mode="online",
        )
        with pytest.raises(ValueError, match="API key is required for online ASR mode"):
            processor.transcribe(str(audio_path))

    def test_online_mode_verbose_json_segments(self, tmp_path, monkeypatch):
        import io
        import json as _json

        audio_path = tmp_path / "meeting.mp3"
        audio_path.write_bytes(b"ID3-fake-mp3-bytes")

        captured = {}

        def fake_urlopen(req, timeout=None):
            captured["url"] = req.full_url
            captured["headers"] = dict(req.header_items())
            captured["body"] = req.data
            captured["timeout"] = timeout
            payload = {
                "task": "transcribe",
                "language": "en",
                "duration": 12.5,
                "text": "Hello team. Quarterly revenue grew.",
                "segments": [
                    {"start": 0.0, "end": 4.2, "text": " Hello team. "},
                    {"start": 4.2, "end": 4.5, "text": "   "},
                    {"start": 4.5, "end": 12.5, "text": "Quarterly revenue grew."},
                ],
            }
            resp = io.BytesIO(_json.dumps(payload).encode("utf-8"))
            resp.__enter__ = lambda s: s
            resp.__exit__ = lambda s, *args: None
            return resp

        monkeypatch.setattr(
            "raganything.modalprocessors_audio.urllib.request.urlopen",
            fake_urlopen,
        )

        processor = AudioModalProcessor(
            lightrag=_FakeLightRAG(),
            modal_caption_func=AsyncMock(),
            asr_mode="online",
            asr_model="whisper-large-v3",
            asr_api_key="sk-test-key",
            asr_base_url="https://api.example.com/v1/",
            language="en",
            asr_timeout=45.0,
        )

        segments = processor.transcribe(str(audio_path))
        assert segments == [
            {"start": 0.0, "end": 4.2, "text": "Hello team."},
            {"start": 4.5, "end": 12.5, "text": "Quarterly revenue grew."},
        ]
        assert captured["url"] == "https://api.example.com/v1/audio/transcriptions"
        assert captured["headers"].get("Authorization") == "Bearer sk-test-key"
        assert b"whisper-large-v3" in captured["body"]
        assert b"verbose_json" in captured["body"]
        assert b"ID3-fake-mp3-bytes" in captured["body"]
        assert captured["timeout"] == 45.0

    def test_online_mode_text_only_json_and_http_error(self, tmp_path, monkeypatch):
        import io
        import urllib.error

        audio_path = tmp_path / "clip.wav"
        audio_path.write_bytes(b"RIFF-fake")

        def fake_urlopen_text(req, timeout=None):
            resp = io.BytesIO(b'{"text": "Single block transcript", "duration": 8.0}')
            return resp

        monkeypatch.setattr(
            "raganything.modalprocessors_audio.urllib.request.urlopen",
            fake_urlopen_text,
        )

        processor = AudioModalProcessor(
            lightrag=_FakeLightRAG(),
            modal_caption_func=AsyncMock(),
            asr_mode="online",
            asr_api_key="sk-test",
        )
        assert processor.transcribe(str(audio_path)) == [
            {"start": 0.0, "end": 8.0, "text": "Single block transcript"}
        ]

        def fake_urlopen_err(req, timeout=None):
            raise urllib.error.HTTPError(
                url=req.full_url,
                code=401,
                msg="Unauthorized",
                hdrs=None,
                fp=io.BytesIO(b'{"error": "invalid_api_key"}'),
            )

        monkeypatch.setattr(
            "raganything.modalprocessors_audio.urllib.request.urlopen",
            fake_urlopen_err,
        )
        with pytest.raises(RuntimeError, match="HTTP 401"):
            processor.transcribe(str(audio_path))

    def test_custom_mode_sync_variants(self, tmp_path):
        audio_path = tmp_path / "custom.wav"
        audio_path.write_bytes(b"wav")

        received = {}

        def custom_asr(path, language=None, model=None):
            received["path"] = path
            received["language"] = language
            received["model"] = model
            return [
                {"start": 0, "end": 3.5, "text": "Custom segment one"},
                {"start": 3.5, "end": 7.0, "text": "Custom segment two"},
            ]

        processor = AudioModalProcessor(
            lightrag=_FakeLightRAG(),
            modal_caption_func=AsyncMock(),
            asr_mode="custom",
            asr_func=custom_asr,
            asr_model="paraformer-v2",
            language="zh",
        )
        segments = processor.transcribe(str(audio_path))
        assert segments == [
            {"start": 0, "end": 3.5, "text": "Custom segment one"},
            {"start": 3.5, "end": 7.0, "text": "Custom segment two"},
        ]
        assert received == {
            "path": str(audio_path),
            "language": "zh",
            "model": "paraformer-v2",
        }

        # Plain string return from single-arg callable
        str_processor = AudioModalProcessor(
            lightrag=_FakeLightRAG(),
            modal_caption_func=AsyncMock(),
            asr_func=lambda p: "  Direct string transcript  ",
        )
        assert str_processor.transcribe(str(audio_path)) == [
            {"start": 0.0, "end": 0.0, "text": "Direct string transcript"}
        ]

    @pytest.mark.parametrize("as_object", [False, True])
    def test_custom_mode_single_timed_segment(self, tmp_path, as_object):
        from types import SimpleNamespace

        audio = tmp_path / "single.wav"
        audio.write_bytes(b"wav")
        item = {"start": 2.5, "end": 4.0, "text": "  Only utterance  "}
        result = SimpleNamespace(**item) if as_object else item
        processor = AudioModalProcessor(
            lightrag=_FakeLightRAG(),
            modal_caption_func=AsyncMock(),
            asr_func=lambda path: result,
        )
        assert processor.transcribe(str(audio)) == [
            {"start": 2.5, "end": 4.0, "text": "Only utterance"}
        ]

    @pytest.mark.asyncio
    async def test_custom_mode_async_callable_end_to_end(self, tmp_path):
        audio_path = tmp_path / "async_call.mp3"
        audio_path.write_bytes(b"mp3")

        async def async_asr(path, **kwargs):
            await asyncio.sleep(0)
            return {
                "segments": [
                    {"start": 0.0, "end": 5.0, "text": "Async segment A"},
                    {"start": 5.0, "end": 10.0, "text": "Async segment B"},
                ]
            }

        import asyncio

        processor = AudioModalProcessor(
            lightrag=_FakeLightRAG(),
            modal_caption_func=AsyncMock(),
            asr_func=async_asr,
        )

        # Direct call inside a running event loop
        direct_segments = processor.transcribe(str(audio_path))
        assert len(direct_segments) == 2

        # End-to-end via generate_description_only
        desc, entity_info = await processor.generate_description_only(
            {"audio_path": str(audio_path)}, "audio"
        )
        assert "[0:00-0:05] Async segment A" in desc
        assert "[0:05-0:10] Async segment B" in desc
        assert entity_info["entity_type"] == "audio"

    def test_config_and_raganything_asr_wiring(self, tmp_path, monkeypatch):
        from raganything.config import RAGAnythingConfig
        from raganything.raganything import RAGAnything

        monkeypatch.setattr(
            "raganything.modalprocessors_audio.importlib.util.find_spec",
            lambda name: None,
        )
        cfg = RAGAnythingConfig(
            working_dir=str(tmp_path / "rag_storage"),
            enable_audio_processing=True,
            asr_mode="online",
            asr_model="whisper-1",
            asr_api_key="sk-online",
            asr_base_url="https://api.openai.com/v1",
            asr_language="id",
        )
        fake_lightrag = _FakeLightRAG(tokenizer=MagicMock())
        rag = RAGAnything(
            lightrag=fake_lightrag,
            llm_model_func=AsyncMock(),
            config=cfg,
        )
        rag._initialize_processors()
        assert "audio" in rag.modal_processors
        audio_proc = rag.modal_processors["audio"]
        assert audio_proc.asr_mode == "online"
        assert audio_proc.asr_model == "whisper-1"
        assert audio_proc.asr_api_key == "sk-online"
        assert audio_proc.language == "id"


@pytest.mark.asyncio
async def test_lazy_custom_asr_segments_stay_on_the_callback_thread(tmp_path):
    from threading import get_ident

    audio = tmp_path / "speech.wav"
    audio.write_bytes(b"RIFF")
    threads = []

    def segments():
        threads.append(get_ident())
        yield {"start": 1, "end": 2, "text": " Lazy transcript. "}

    def asr(path, **kwargs):
        threads.append(get_ident())
        return segments()

    processor = AudioModalProcessor(
        lightrag=MagicMock(), modal_caption_func=None, asr_func=asr
    )
    result = await processor.atranscribe(str(audio))

    assert threads[0] != get_ident()
    assert threads[1] == threads[0]
    assert result == [{"start": 1, "end": 2, "text": "Lazy transcript."}]


@pytest.mark.asyncio
@pytest.mark.parametrize("wrapped", [False, True])
async def test_custom_async_asr_keeps_the_callers_event_loop(tmp_path, wrapped):
    import asyncio

    audio = tmp_path / "speech.wav"
    audio.write_bytes(b"RIFF")
    loop = asyncio.get_running_loop()
    observed = []

    async def asr(path, **kwargs):
        observed.append(asyncio.get_running_loop())
        await asyncio.sleep(0)
        return [{"start": 0, "end": 1, "text": "Revenue is 42."}]

    def wrapper(path, **kwargs):
        return asr(path, **kwargs)

    processor = AudioModalProcessor(
        lightrag=MagicMock(),
        modal_caption_func=None,
        asr_func=wrapper if wrapped else asr,
    )
    segments = await processor.atranscribe(str(audio))
    assert observed == [loop]
    assert segments[0]["text"] == "Revenue is 42."


@pytest.mark.parametrize(
    "name,sent",
    [
        ('Interview "final".mp3', "Interview %22final%22.mp3"),
        ("two\r\nlines.mp3", "two%0D%0Alines.mp3"),
        ("100% done\\take.mp3", "100% done\\take.mp3"),
        ("Встреча.mp3", "Встреча.mp3"),
    ],
)
def test_online_asr_escapes_filename_in_multipart_header(name, sent):
    processor = AudioModalProcessor(
        lightrag=MagicMock(),
        modal_caption_func=None,
        asr_mode="online",
        asr_api_key="test-only-placeholder",
    )
    body, _ = processor._build_multipart_form_data(
        fields={"model": "whisper-1"},
        file_field="file",
        filename=name,
        file_bytes=b'raw "audio"\r\n',
        content_type="audio/mpeg",
    )

    _, _, file_part = body.partition(b'name="model"\r\n\r\nwhisper-1\r\n')
    boundary, headers, *_ = file_part.split(b"\r\n")
    assert headers.decode() == (
        f'Content-Disposition: form-data; name="file"; filename="{sent}"'
    )
    # Only the header is escaped; the audio bytes are sent as they are.
    assert file_part.endswith(b'\r\n\r\nraw "audio"\r\n\r\n' + boundary + b"--\r\n")


def test_online_asr_uses_real_http_and_rejects_html(tmp_path):
    import json
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import threading

    requests = []
    response = [
        json.dumps(
            {"segments": [{"start": 0, "end": 1.5, "text": "Forty two."}]}
        ).encode()
    ]

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            requests.append(
                (self.path, self.rfile.read(int(self.headers["Content-Length"])))
            )
            self.send_response(200)
            self.end_headers()
            self.wfile.write(response[0])

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    audio = tmp_path / "speech.wav"
    audio.write_bytes(b"RIFF TEST AUDIO")
    try:
        processor = AudioModalProcessor(
            lightrag=MagicMock(),
            modal_caption_func=None,
            asr_mode="online",
            asr_api_key="test-only-placeholder",
            asr_base_url=f"http://127.0.0.1:{server.server_port}/v1",
        )
        assert processor.transcribe(str(audio))[0]["text"] == "Forty two."
        assert requests[0][0] == "/v1/audio/transcriptions"
        assert b"RIFF TEST AUDIO" in requests[0][1]
        assert b"verbose_json" in requests[0][1]
        response[0] = b"<html>Upstream unavailable</html>"
        with pytest.raises(RuntimeError, match="JSON transcription"):
            processor.transcribe(str(audio))
    finally:
        server.shutdown()
        worker.join()
        server.server_close()


@pytest.mark.parametrize(
    "mode,callback",
    [("custom", None), ("custom", "not-callable"), ("unsupported", None)],
)
def test_invalid_asr_configuration_cannot_fall_back_to_metadata(
    tmp_path, mode, callback
):
    from raganything import RAGAnything, RAGAnythingConfig

    rag = RAGAnything(
        config=RAGAnythingConfig(
            working_dir=str(tmp_path), enable_audio_processing=True, asr_mode=mode
        ),
        lightrag=MagicMock(),
        asr_model_func=callback,
    )
    rag.finalize_storages = AsyncMock()
    for _ in range(2):
        with pytest.raises(ValueError, match="ASR|asr"):
            rag._initialize_processors()
        assert not rag.modal_processors
