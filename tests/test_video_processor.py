"""Tests for the VideoModalProcessor."""

import asyncio
import threading
from dataclasses import dataclass
from unittest.mock import AsyncMock, MagicMock

import pytest

from raganything.modalprocessors_video import (
    VideoModalProcessor,
    is_video_file,
    video_deps_available,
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
    max_parallel_insert: int = 2


@pytest.mark.parametrize("operation", ["get", "set", "read", "duration"])
def test_video_capture_released_on_decoder_error(monkeypatch, operation):
    processor = VideoModalProcessor(
        lightrag=_FakeLightRAG(), modal_caption_func=AsyncMock()
    )
    cv2 = MagicMock()
    cap = cv2.VideoCapture.return_value
    cap.get.return_value = 30
    monkeypatch.setattr("raganything.modalprocessors_video._load_cv2", lambda: cv2)

    if operation == "duration":
        import sys

        scenedetect = MagicMock()
        scenedetect.detect.return_value = []
        monkeypatch.setitem(sys.modules, "scenedetect", scenedetect)
        cap.get.side_effect = RuntimeError("decoder failed")
    else:
        getattr(cap, operation).side_effect = RuntimeError("decoder failed")

    with pytest.raises(RuntimeError, match="decoder failed"):
        if operation == "duration":
            processor._detect_scenes("video.mp4")
        else:
            processor._extract_frame_at("video.mp4", 1.0)
    cap.release.assert_called_once_with()


@pytest.mark.parametrize("raises", [False, True])
def test_failed_frame_write_removes_temporary_file(monkeypatch, tmp_path, raises):
    processor = VideoModalProcessor(
        lightrag=_FakeLightRAG(), modal_caption_func=AsyncMock()
    )
    cv2 = MagicMock()
    cap = cv2.VideoCapture.return_value
    cap.get.return_value = 30
    cap.read.return_value = (True, object())
    cv2.imwrite.return_value = False
    if raises:
        cv2.imwrite.side_effect = RuntimeError("encoding failed")
    monkeypatch.setattr("raganything.modalprocessors_video._load_cv2", lambda: cv2)
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))

    if raises:
        with pytest.raises(RuntimeError, match="encoding failed"):
            processor._extract_frame_at("video.mp4", 1.0)
    else:
        assert processor._extract_frame_at("video.mp4", 1.0) is None
    cap.release.assert_called_once()
    assert not list(tmp_path.glob("raganything_vframe_*"))


@pytest.mark.parametrize("kind", ["frame", "audio"])
def test_cancelled_extraction_discards_late_file(tmp_path, kind):
    processor = VideoModalProcessor(
        lightrag=_FakeLightRAG(), modal_caption_func=AsyncMock()
    )
    output = tmp_path / ("frame.jpg" if kind == "frame" else "audio.wav")
    release = threading.Event()
    written = threading.Event()

    async def cancel_during_extraction():
        loop = asyncio.get_running_loop()
        started = asyncio.Event()

        def extract(*args):
            loop.call_soon_threadsafe(started.set)
            assert release.wait(10)
            output.write_bytes(b"media")
            written.set()
            return str(output)

        if kind == "frame":
            processor._extract_frame_at = extract
            work = processor._describe_scenes("video.mp4", [(0, 1)])
        else:
            processor._extract_audio_track = extract
            work = processor._transcribe_audio_track("video.mp4")

        task = asyncio.create_task(work)
        try:
            await asyncio.wait_for(started.wait(), 5)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task, 5)
        finally:
            release.set()

    # asyncio.run joins the default executor, including the cancelled call's worker.
    asyncio.run(cancel_during_extraction())
    assert written.is_set()
    assert not output.exists()


class TestIsVideoFile:
    """Test video file detection."""

    def test_supported_extensions(self):
        assert is_video_file("meeting.mp4")
        assert is_video_file("recording.mov")
        assert is_video_file("demo.webm")
        assert is_video_file("clip.avi")
        assert is_video_file("video.mkv")
        assert is_video_file("/path/to/file.MP4")  # case insensitive
        assert is_video_file("stream.flv")
        assert is_video_file("screen.m4v")

    def test_unsupported_extensions(self):
        assert not is_video_file("document.pdf")
        assert not is_video_file("image.png")
        assert not is_video_file("audio.mp3")
        assert not is_video_file("text.txt")
        assert not is_video_file("no_extension")


class TestVideoModalProcessorInit:
    """Test VideoModalProcessor initialization."""

    def test_default_init(self):
        lightrag = _FakeLightRAG()
        caption_func = AsyncMock()

        processor = VideoModalProcessor(
            lightrag=lightrag,
            modal_caption_func=caption_func,
        )
        assert processor.whisper_model_name == "base"
        assert processor.min_scene_duration == 5.0
        assert processor.max_scenes == 50
        assert processor.scene_threshold == 27.0

    def test_custom_config(self):
        lightrag = _FakeLightRAG()
        caption_func = AsyncMock()

        processor = VideoModalProcessor(
            lightrag=lightrag,
            modal_caption_func=caption_func,
            whisper_model="large-v3",
            min_scene_duration=10.0,
            max_scenes=20,
            scene_threshold=30.0,
        )
        assert processor.whisper_model_name == "large-v3"
        assert processor.min_scene_duration == 10.0
        assert processor.max_scenes == 20
        assert processor.scene_threshold == 30.0

    def test_max_windows_zero_rejected(self):
        # 0 is falsy in _plan_windows, so the cap would be silently ignored
        with pytest.raises(ValueError, match="max_windows must be greater than zero"):
            VideoModalProcessor(
                lightrag=_FakeLightRAG(),
                modal_caption_func=AsyncMock(),
                max_windows=0,
            )

    def test_max_windows_negative_rejected(self):
        # A negative cap makes _redistribute return no windows at all, which
        # later surfaces as a misleading "No scenes or speech detected" error
        with pytest.raises(ValueError, match="max_windows must be greater than zero"):
            VideoModalProcessor(
                lightrag=_FakeLightRAG(),
                modal_caption_func=AsyncMock(),
                max_windows=-1,
            )

    def test_max_windows_positive_accepted(self):
        for max_windows in (1, 2, 100):
            processor = VideoModalProcessor(
                lightrag=_FakeLightRAG(),
                modal_caption_func=AsyncMock(),
                max_windows=max_windows,
            )
            assert processor.max_windows == max_windows


class TestTimestampFormatting:
    """Test timestamp formatting."""

    def setup_method(self):
        lightrag = _FakeLightRAG()
        self.processor = VideoModalProcessor(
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


class TestGetTranscriptInRange:
    """Test transcript time-range filtering."""

    def setup_method(self):
        lightrag = _FakeLightRAG()
        self.processor = VideoModalProcessor(
            lightrag=lightrag,
            modal_caption_func=AsyncMock(),
        )

    def test_overlapping_segments(self):
        transcript = [
            {"start": 0, "end": 10, "text": "Hello"},
            {"start": 10, "end": 20, "text": "World"},
            {"start": 20, "end": 30, "text": "Goodbye"},
        ]
        result = self.processor._get_transcript_in_range(transcript, 5, 25)
        assert "Hello" in result
        assert "World" in result
        assert "Goodbye" in result

    def test_no_overlap(self):
        transcript = [
            {"start": 0, "end": 10, "text": "Hello"},
            {"start": 50, "end": 60, "text": "Later"},
        ]
        result = self.processor._get_transcript_in_range(transcript, 20, 40)
        assert result == ""

    def test_exact_boundaries(self):
        transcript = [
            {"start": 10, "end": 20, "text": "Exact"},
        ]
        result = self.processor._get_transcript_in_range(transcript, 10, 20)
        assert "Exact" in result


class TestMergeChannels:
    """Test visual + audio channel merging."""

    def setup_method(self):
        lightrag = _FakeLightRAG()
        self.processor = VideoModalProcessor(
            lightrag=lightrag,
            modal_caption_func=AsyncMock(),
        )

    def test_both_channels(self):
        visual = [{"start": 0, "end": 30, "visual": "PPT showing revenue chart"}]
        audio = [{"start": 5, "end": 25, "text": "Revenue grew 23%"}]

        result = self.processor._merge_channels(visual, audio)
        assert "画面：PPT showing revenue chart" in result
        assert "语音：Revenue grew 23%" in result
        assert "[0:00-0:30]" in result

    def test_visual_only(self):
        visual = [{"start": 0, "end": 30, "visual": "Surveillance footage"}]
        audio = []

        result = self.processor._merge_channels(visual, audio)
        assert "画面：Surveillance footage" in result
        assert "语音" not in result

    def test_audio_only(self):
        visual = [{"start": 0, "end": 30, "visual": ""}]
        audio = [{"start": 0, "end": 30, "text": "Just audio content"}]

        result = self.processor._merge_channels(visual, audio)
        assert "语音：Just audio content" in result

    def test_multiple_scenes(self):
        visual = [
            {"start": 0, "end": 30, "visual": "Scene 1"},
            {"start": 30, "end": 60, "visual": "Scene 2"},
        ]
        audio = [
            {"start": 5, "end": 25, "text": "First part"},
            {"start": 35, "end": 55, "text": "Second part"},
        ]

        result = self.processor._merge_channels(visual, audio)
        assert "Scene 1" in result
        assert "Scene 2" in result
        assert "First part" in result
        assert "Second part" in result

    def test_empty_both(self):
        result = self.processor._merge_channels([], [])
        assert result == ""


@pytest.mark.asyncio
class TestGenerateDescriptionOnly:
    """Test the generate_description_only method."""

    async def test_missing_file(self):
        lightrag = _FakeLightRAG()
        processor = VideoModalProcessor(
            lightrag=lightrag,
            modal_caption_func=AsyncMock(),
        )

        result, entity_info = await processor.generate_description_only(
            {"video_path": "/nonexistent/video.mp4"},
            "video",
        )
        assert entity_info["entity_type"] == "video"

    async def test_with_mocked_pipeline(self, tmp_path):
        lightrag = _FakeLightRAG()
        caption_func = AsyncMock(return_value="A person presenting slides")
        processor = VideoModalProcessor(
            lightrag=lightrag,
            modal_caption_func=caption_func,
        )

        # Mock internal methods
        processor._detect_scenes = MagicMock(return_value=[(0, 30), (30, 60)])
        processor._describe_scenes = AsyncMock(
            return_value=[
                {"start": 0, "end": 30, "visual": "Presenter with slides"},
                {"start": 30, "end": 60, "visual": "Demo of product"},
            ]
        )
        processor._extract_audio_track = MagicMock(return_value=None)

        # generate_description_only checks the path exists before running the
        # (mocked) pipeline, so point it at a real, empty file.
        video_file = tmp_path / "test.mp4"
        video_file.write_bytes(b"")

        result, entity_info = await processor.generate_description_only(
            {"video_path": str(video_file)},
            "video",
        )

        assert "Presenter with slides" in result
        assert "Demo of product" in result
        assert entity_info["entity_type"] == "video"
        assert "video_test" in entity_info["entity_name"]


class TestPlanWindows:
    """Test scene -> window grouping and redistribution."""

    def _processor(self, max_scenes=50, max_windows=100, chunk_token_size=100000):
        lightrag = _FakeLightRAG(chunk_token_size=chunk_token_size)
        return VideoModalProcessor(
            lightrag=lightrag,
            modal_caption_func=AsyncMock(),
            max_scenes=max_scenes,
            max_windows=max_windows,
        )

    def _scenes(self, n):
        return [
            {"start": i * 10, "end": i * 10 + 10, "visual": f"scene {i}"}
            for i in range(n)
        ]

    def test_empty(self):
        assert self._processor()._plan_windows([]) == []

    def test_single_window_when_under_max_scenes(self):
        processor = self._processor(max_scenes=50)
        windows = processor._plan_windows(self._scenes(5))
        assert len(windows) == 1

    def test_splits_by_max_scenes(self):
        processor = self._processor(max_scenes=2)
        windows = processor._plan_windows(self._scenes(5))
        # 5 scenes / 2 per window -> 3 windows (2, 2, 1), no scene dropped
        assert len(windows) == 3
        assert sum(len(w) for w in windows) == 5

    def test_max_windows_redistributes(self):
        processor = self._processor(max_scenes=1, max_windows=2)
        windows = processor._plan_windows(self._scenes(6))
        # max_scenes=1 would give 6 windows, but max_windows caps to 2 groups
        assert len(windows) == 2
        assert sum(len(w) for w in windows) == 6  # all scenes preserved

    def test_max_windows_one_keeps_all_scenes(self):
        processor = self._processor(max_scenes=1, max_windows=1)
        windows = processor._plan_windows(self._scenes(6))
        assert len(windows) == 1
        assert sum(len(w) for w in windows) == 6  # all scenes preserved

    def test_audio_only_rows_participate_in_the_token_budget(self):
        processor = self._processor(chunk_token_size=20)
        transcript = [
            {"start": i * 10, "end": i * 10 + 5, "text": letter * 60}
            for i, letter in enumerate("ABC")
        ]
        rows = processor._add_audio_only_segments([], transcript)

        windows = processor._plan_windows(rows)

        assert windows == [[row] for row in rows]
        assert [row for window in windows for row in window] == rows

    def test_audio_only_rows_can_share_a_window_under_budget(self):
        processor = self._processor(chunk_token_size=40)
        rows = [
            {"visual": "", "audio": "A" * 60},
            {"visual": "", "audio": "B" * 60},
        ]

        assert processor._plan_windows(rows) == [rows]

    def test_visual_and_explicit_audio_text_share_one_budget(self):
        processor = self._processor(chunk_token_size=20)
        rows = [
            {"visual": "V" * 40, "audio": "A" * 20},
            {"visual": "W" * 40, "audio": "B" * 20},
        ]

        assert processor._plan_windows(rows) == [[rows[0]], [rows[1]]]

    def test_visual_only_budget_is_unchanged(self):
        processor = self._processor(chunk_token_size=20)
        rows = [{"visual": "A" * 40}, {"visual": "B" * 40}]

        assert processor._plan_windows(rows) == [rows]

    def test_one_oversized_audio_row_is_kept_whole(self):
        processor = self._processor(chunk_token_size=20)
        rows = [{"visual": "", "audio": "A" * 200}]

        assert processor._plan_windows(rows) == [rows]

    def test_max_windows_still_redistributes_audio_rows_without_loss(self):
        processor = self._processor(chunk_token_size=20, max_windows=2)
        rows = [{"visual": "", "audio": letter * 60} for letter in "ABC"]

        windows = processor._plan_windows(rows)

        assert len(windows) == 2
        assert [row for window in windows for row in window] == rows

    def test_redistribute_preserves_order(self):
        items = [{"i": i} for i in range(7)]
        groups = VideoModalProcessor._redistribute(items, 3)
        assert sum(len(g) for g in groups) == 7
        flat = [x["i"] for g in groups for x in g]
        assert flat == list(range(7))


@pytest.mark.asyncio
class TestVideoChunkSections:
    """Test the 1->N generate_chunk_sections for video."""

    def _processor(self, max_scenes=1):
        return VideoModalProcessor(
            lightrag=_FakeLightRAG(),
            modal_caption_func=AsyncMock(return_value="desc"),
            max_scenes=max_scenes,
        )

    async def test_multiple_windows(self, tmp_path):
        processor = self._processor(max_scenes=1)
        processor._detect_scenes = MagicMock(return_value=[(0, 30), (30, 60), (60, 90)])
        processor._describe_scenes = AsyncMock(
            return_value=[
                {"start": 0, "end": 30, "visual": "Scene A"},
                {"start": 30, "end": 60, "visual": "Scene B"},
                {"start": 60, "end": 90, "visual": "Scene C"},
            ]
        )
        processor._transcribe_audio_track = AsyncMock(return_value=[])

        video_file = tmp_path / "clip.mp4"
        video_file.write_bytes(b"")

        sections = await processor.generate_chunk_sections(
            {"video_path": str(video_file)}, "video"
        )
        assert len(sections) == 3
        assert [s["window_meta"]["part"] for s in sections] == [1, 2, 3]
        names = [s["entity_info"]["entity_name"] for s in sections]
        assert names == ["video_clip_part1", "video_clip_part2", "video_clip_part3"]
        joined = "\n".join(s["description"] for s in sections)
        for label in ("Scene A", "Scene B", "Scene C"):
            assert label in joined

    async def test_aligned_speech_counts_toward_visual_window_budget(self, tmp_path):
        class WordTokenizer:
            def encode(self, text):
                return text.split()

        processor = VideoModalProcessor(
            lightrag=_FakeLightRAG(tokenizer=WordTokenizer(), chunk_token_size=8),
            modal_caption_func=AsyncMock(),
        )
        scenes = [(0, 10), (10, 20)]
        processor._detect_scenes = MagicMock(return_value=scenes)
        processor._describe_scenes = AsyncMock(
            return_value=[
                {"start": 0, "end": 10, "visual": "slide"},
                {"start": 10, "end": 20, "visual": "diagram"},
            ]
        )
        first_speech = "first speaker explains setup"
        second_speech = "second speaker adds details"
        processor._transcribe_audio_track = AsyncMock(
            return_value=[
                {"start": 1, "end": 9, "text": first_speech},
                {"start": 11, "end": 19, "text": second_speech},
            ]
        )
        video = tmp_path / "clip.mp4"
        video.touch()

        sections = await processor.generate_chunk_sections(
            {"video_path": str(video)}, "video"
        )

        # Visual text alone uses 2 tokens; adding aligned speech makes 5 per row.
        assert len(sections) == 2
        assert [section["window_meta"] for section in sections] == [
            {"start": 0, "end": 10, "part": 1, "total": 2},
            {"start": 10, "end": 20, "part": 2, "total": 2},
        ]
        first, second = (section["description"] for section in sections)
        assert "slide" in first and first.count(first_speech) == 1
        assert "diagram" in second and second.count(second_speech) == 1
        assert second_speech not in first and first_speech not in second
        processor._transcribe_audio_track.assert_awaited_once_with(str(video))
        processor.modal_caption_func.assert_not_awaited()

    async def test_tail_audio_beyond_last_scene_is_kept(self, tmp_path):
        processor = self._processor(max_scenes=50)
        processor._detect_scenes = MagicMock(return_value=[(0, 30)])
        processor._describe_scenes = AsyncMock(
            return_value=[{"start": 0, "end": 30, "visual": "Only scene"}]
        )
        # Audio that starts after the last scene end (30s)
        processor._transcribe_audio_track = AsyncMock(
            return_value=[{"start": 35, "end": 45, "text": "trailing speech"}]
        )

        video_file = tmp_path / "clip.mp4"
        video_file.write_bytes(b"")

        sections = await processor.generate_chunk_sections(
            {"video_path": str(video_file)}, "video"
        )
        joined = "\n".join(s["description"] for s in sections)
        assert "trailing speech" in joined  # tail audio not dropped

    async def test_audio_only_sections_split_by_tokens_and_keep_timestamps(
        self, tmp_path
    ):
        processor = VideoModalProcessor(
            lightrag=_FakeLightRAG(chunk_token_size=20),
            modal_caption_func=AsyncMock(),
        )
        processor._detect_scenes = MagicMock(return_value=[])
        processor._describe_scenes = AsyncMock(return_value=[])
        transcript = [
            {"start": i * 10, "end": i * 10 + 5, "text": letter * 60}
            for i, letter in enumerate("ABC")
        ]
        processor._transcribe_audio_track = AsyncMock(return_value=transcript)
        video = tmp_path / "speech.mp4"
        video.write_bytes(b"")

        sections = await processor.generate_chunk_sections(
            {"video_path": str(video)}, "video"
        )

        assert len(sections) == 3
        for part, (section, segment) in enumerate(zip(sections, transcript), start=1):
            assert section["window_meta"] == {
                "start": segment["start"],
                "end": segment["end"],
                "part": part,
                "total": 3,
            }
            assert segment["text"] in section["description"]
            assert section["entity_info"]["entity_name"] == f"video_speech_part{part}"
        combined = "\n".join(section["description"] for section in sections)
        for segment in transcript:
            assert combined.count(segment["text"]) == 1
        processor.modal_caption_func.assert_not_awaited()

    async def test_contiguous_audio_only_segments_stay_separate_and_split_by_tokens(
        self, tmp_path
    ):
        processor = VideoModalProcessor(
            lightrag=_FakeLightRAG(chunk_token_size=20),
            modal_caption_func=AsyncMock(),
        )
        processor._detect_scenes = MagicMock(return_value=[])
        processor._describe_scenes = AsyncMock(return_value=[])
        # Whisper emits back-to-back segments where segment[i]["end"] == segment[i+1]["start"].
        transcript = [
            {"start": 0.0, "end": 10.0, "text": "A" * 60},
            {"start": 10.0, "end": 20.0, "text": "B" * 60},
            {"start": 20.0, "end": 30.0, "text": "C" * 60},
        ]
        processor._transcribe_audio_track = AsyncMock(return_value=transcript)
        video = tmp_path / "contiguous.mp4"
        video.write_bytes(b"")

        sections = await processor.generate_chunk_sections(
            {"video_path": str(video)}, "video"
        )

        assert len(sections) == 3
        for part, (section, segment) in enumerate(zip(sections, transcript), start=1):
            assert section["window_meta"] == {
                "start": segment["start"],
                "end": segment["end"],
                "part": part,
                "total": 3,
            }
            assert segment["text"] in section["description"]
        assert "[0:00-0:10]" in sections[0]["description"]
        assert "[0:10-0:20]" in sections[1]["description"]
        assert "[0:20-0:30]" in sections[2]["description"]


@pytest.mark.asyncio
class TestDescribeScenesSystemPrompt:
    """Frame description must pass a system prompt (matches ImageModalProcessor)."""

    async def test_passes_system_prompt_and_image_data(self, tmp_path):
        from raganything.prompt import PROMPTS

        cap = AsyncMock(return_value="a solid red frame")
        proc = VideoModalProcessor(lightrag=_FakeLightRAG(), modal_caption_func=cap)

        # Stub frame extraction to a real (tiny) file so base64 encoding works
        # without OpenCV; _describe_scenes calls it via asyncio.to_thread.
        frame = tmp_path / "frame.jpg"
        frame.write_bytes(b"\xff\xd8\xff\xd9")
        proc._extract_frame_at = MagicMock(return_value=str(frame))

        out = await proc._describe_scenes("/v.mp4", [(0, 10)])
        assert out == [{"start": 0, "end": 10, "visual": "a solid red frame"}]

        assert cap.await_count == 1
        kwargs = cap.call_args.kwargs
        assert kwargs.get("system_prompt") == PROMPTS["IMAGE_ANALYSIS_SYSTEM"]
        assert kwargs.get("image_data")  # base64 of the frame was passed
        # temp frame is cleaned up afterwards
        assert not frame.exists()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "entrypoint", ["generate_description_only", "generate_chunk_sections"]
)
@pytest.mark.parametrize("visual_mode", ["normal", "no_scenes", "frame_failure"])
async def test_video_preserves_speech_outside_retained_scenes(
    tmp_path, monkeypatch, entrypoint, visual_mode
):
    import sys
    from types import SimpleNamespace

    processor = VideoModalProcessor(
        lightrag=_FakeLightRAG(),
        modal_caption_func=AsyncMock(return_value="slide"),
        max_scenes=1,
    )
    # Preserve short-scene filtering, scene descriptions, merging and window
    # planning; substitute external scene detection, decoding and ASR only.
    scenes = [] if visual_mode == "no_scenes" else [(3, 15), (18, 30)]
    if visual_mode == "no_scenes":
        processor._detect_scenes = MagicMock(return_value=[])
    else:

        def timecode(seconds):
            return SimpleNamespace(get_seconds=lambda: seconds)

        raw_scenes = [(0, 3), (3, 15), (15, 18), (18, 30)]
        monkeypatch.setitem(
            sys.modules,
            "scenedetect",
            SimpleNamespace(
                detect=lambda *args, **kwargs: [
                    (timecode(start), timecode(end)) for start, end in raw_scenes
                ],
                ContentDetector=lambda **kwargs: None,
            ),
        )
    processor._extract_frame_at = MagicMock(return_value=None)
    if visual_mode == "normal":

        def frame_at(path, timestamp):
            frame = tmp_path / f"{timestamp}.jpg"
            frame.write_bytes(b"\xff\xd8\xff\xd9")
            return str(frame)

        processor._extract_frame_at = MagicMock(side_effect=frame_at)

    transcript = [
        {"start": 0, "end": 2, "text": "opening_fact"},
        {"start": 5, "end": 10, "text": "scene_fact"},
        # This is already covered by the first scene. Adding the internal gap
        # must not repeat its text in a newly inserted audio-only row.
        {"start": 14, "end": 17, "text": "cross_boundary_fact"},
        {"start": 15, "end": 17, "text": "internal_fact"},
        {"start": 32, "end": 34, "text": "trailing_fact"},
    ]
    processor._transcribe_audio_track = AsyncMock(return_value=transcript)
    video_file = tmp_path / "clip.mp4"
    video_file.write_bytes(b"")
    result = await getattr(processor, entrypoint)(
        {"video_path": str(video_file)}, "video"
    )
    if entrypoint == "generate_description_only":
        description, entity = result
    else:
        description = "\n".join(section["description"] for section in result)
    for segment in transcript:
        assert description.count(segment["text"]) == 1
    if entrypoint == "generate_description_only":
        assert "0:34 duration" in entity["summary"]
    else:
        # Audio-only coverage participates in ordered section/window metadata.
        assert result[0]["window_meta"]["start"] == 0
        assert result[-1]["window_meta"]["end"] == 34
        assert [s["window_meta"]["start"] for s in result] == sorted(
            s["window_meta"]["start"] for s in result
        )
    assert "[0:00-0:02]" in description
    assert "[0:32-0:34]" in description
    assert processor.modal_caption_func.await_count == (
        len(scenes) if visual_mode == "normal" else 0
    )


def test_audio_only_coverage_keeps_visual_input_and_coalesces_overlapping_speech():
    visual = [{"start": 5, "end": 10, "visual": "slide"}]
    audio = [
        {"start": 0, "end": 2, "text": "first"},
        {"start": 1, "end": 3, "text": "second"},
        {"start": 2, "end": 6, "text": "already covered"},
    ]
    rows = VideoModalProcessor._add_audio_only_segments(visual, audio)
    assert rows == [
        {"start": 0, "end": 3, "visual": "", "audio": "first second"},
        *visual,
    ]
    assert visual == [{"start": 5, "end": 10, "visual": "slide"}]
    processor = VideoModalProcessor(
        lightrag=_FakeLightRAG(), modal_caption_func=AsyncMock()
    )
    merged = processor._merge_channels(rows, audio)
    assert merged.count("already covered") == 1
    assert VideoModalProcessor._add_audio_only_segments(visual, []) == visual
    assert (
        VideoModalProcessor._add_audio_only_segments(visual, list(reversed(audio)))
        == rows
    )


class TestVideoDepsAvailable:
    """Test optional-dependency detection."""

    def test_returns_false_when_any_missing(self, monkeypatch):
        monkeypatch.delenv("ASR_MODE", raising=False)
        monkeypatch.setattr(
            "raganything.modalprocessors_video.importlib.util.find_spec",
            lambda name: None if name == "moviepy" else object(),
        )
        assert video_deps_available() is False

    def test_returns_true_when_all_present(self, monkeypatch):
        monkeypatch.delenv("ASR_MODE", raising=False)
        monkeypatch.setattr(
            "raganything.modalprocessors_video.importlib.util.find_spec",
            lambda name: object(),
        )
        assert video_deps_available() is True

    def test_online_or_custom_asr_does_not_require_faster_whisper(self, monkeypatch):
        monkeypatch.setattr(
            "raganything.modalprocessors_video.importlib.util.find_spec",
            lambda name: None if name == "faster_whisper" else object(),
        )
        assert video_deps_available(asr_mode="online") is True
        assert video_deps_available(asr_mode="custom", asr_func=lambda p: []) is True
        assert video_deps_available(asr_mode="local") is False

    def test_video_processor_forwards_asr_settings_to_audio_processor(self):
        def custom_fn(p):
            return [{"start": 0.0, "end": 1.0, "text": "ok"}]

        vp = VideoModalProcessor(
            lightrag=_FakeLightRAG(),
            modal_caption_func=AsyncMock(),
            asr_mode="custom",
            asr_func=custom_fn,
            language="en",
        )
        assert vp.audio_processor.asr_mode == "custom"
        assert vp.audio_processor.asr_func is custom_fn
        assert vp.audio_processor.language == "en"


class TestVideoProcessorAsrModelResolution:
    """Verify lazy audio_processor creation matches AudioModalProcessor model resolution."""

    @staticmethod
    def _clear_asr_env(monkeypatch):
        for var in (
            "WHISPER_MODEL",
            "ASR_MODEL",
            "ASR_MODE",
            "ASR_API_KEY",
            "OPENAI_API_KEY",
            "ASR_BASE_URL",
            "OPENAI_BASE_URL",
        ):
            monkeypatch.delenv(var, raising=False)

    def test_online_mode_defaults_to_whisper_1_and_honors_env_precedence(
        self, monkeypatch
    ):
        self._clear_asr_env(monkeypatch)

        vp_default = VideoModalProcessor(
            lightrag=_FakeLightRAG(),
            modal_caption_func=AsyncMock(),
            asr_mode="online",
            asr_api_key="sk-test",
        )
        assert vp_default.audio_processor.asr_model == "whisper-1"

        # WHISPER_MODEL must not override online mode's whisper-1 default.
        monkeypatch.setenv("WHISPER_MODEL", "medium")
        vp_with_whisper_env = VideoModalProcessor(
            lightrag=_FakeLightRAG(),
            modal_caption_func=AsyncMock(),
            asr_mode="online",
            asr_api_key="sk-test",
        )
        assert vp_with_whisper_env.audio_processor.asr_model == "whisper-1"

        # ASR_MODEL takes effect over the whisper-1 default and WHISPER_MODEL.
        monkeypatch.setenv("ASR_MODEL", "gpt-4o-mini-transcribe")
        vp_with_asr_env = VideoModalProcessor(
            lightrag=_FakeLightRAG(),
            modal_caption_func=AsyncMock(),
            asr_mode="online",
            asr_api_key="sk-test",
        )
        assert vp_with_asr_env.audio_processor.asr_model == "gpt-4o-mini-transcribe"

        # Explicit whisper_model still works as fallback; explicit asr_model wins.
        vp_explicit_whisper = VideoModalProcessor(
            lightrag=_FakeLightRAG(),
            modal_caption_func=AsyncMock(),
            whisper_model="small",
            asr_mode="online",
            asr_api_key="sk-test",
        )
        assert vp_explicit_whisper.audio_processor.asr_model == "small"

        vp_explicit_both = VideoModalProcessor(
            lightrag=_FakeLightRAG(),
            modal_caption_func=AsyncMock(),
            whisper_model="small",
            asr_mode="online",
            asr_model="whisper-large-v3",
            asr_api_key="sk-test",
        )
        assert vp_explicit_both.audio_processor.asr_model == "whisper-large-v3"

    def test_local_and_custom_modes_preserve_explicit_asr_model(
        self, tmp_path, monkeypatch
    ):
        self._clear_asr_env(monkeypatch)

        vp_local = VideoModalProcessor(
            lightrag=_FakeLightRAG(),
            modal_caption_func=AsyncMock(),
            asr_mode="local",
            asr_model="large-v3",
        )
        assert vp_local.whisper_model_name == "large-v3"
        assert vp_local.audio_processor.whisper_model_name == "large-v3"
        assert vp_local.audio_processor.asr_model == "large-v3"

        monkeypatch.setenv("WHISPER_MODEL", "medium")
        vp_local_whisper_env = VideoModalProcessor(
            lightrag=_FakeLightRAG(),
            modal_caption_func=AsyncMock(),
            asr_mode="local",
        )
        assert vp_local_whisper_env.whisper_model_name == "medium"
        assert vp_local_whisper_env.audio_processor.whisper_model_name == "medium"
        assert vp_local_whisper_env.audio_processor.asr_model == "medium"
        monkeypatch.delenv("WHISPER_MODEL", raising=False)

        vp_local_blank_whisper = VideoModalProcessor(
            lightrag=_FakeLightRAG(),
            modal_caption_func=AsyncMock(),
            whisper_model="",
            asr_mode="local",
            asr_model="large-v3",
        )
        assert vp_local_blank_whisper.audio_processor.asr_model == "large-v3"

        # Explicit whisper_model retains precedence over asr_model in local mode.
        vp_local_both = VideoModalProcessor(
            lightrag=_FakeLightRAG(),
            modal_caption_func=AsyncMock(),
            whisper_model="small",
            asr_mode="local",
            asr_model="large-v3",
        )
        assert vp_local_both.whisper_model_name == "small"
        assert vp_local_both.audio_processor.asr_model == "small"

        audio_path = tmp_path / "speech.wav"
        audio_path.write_bytes(b"RIFF")
        received = {}

        def custom_asr(path, language=None, model=None):
            received["model"] = model
            return [{"start": 0.0, "end": 1.0, "text": "hello"}]

        vp_custom = VideoModalProcessor(
            lightrag=_FakeLightRAG(),
            modal_caption_func=AsyncMock(),
            asr_mode="custom",
            asr_func=custom_asr,
            asr_model="paraformer-v2",
        )
        assert vp_custom.whisper_model_name == "paraformer-v2"
        assert vp_custom.audio_processor.asr_model == "paraformer-v2"
        segments = vp_custom.audio_processor.transcribe(str(audio_path))
        assert segments == [{"start": 0.0, "end": 1.0, "text": "hello"}]
        assert received["model"] == "paraformer-v2"

    def test_online_mode_sends_resolved_model_in_http_request(
        self, tmp_path, monkeypatch
    ):
        import json
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        self._clear_asr_env(monkeypatch)
        for proxy_var in (
            "HTTP_PROXY",
            "HTTPS_PROXY",
            "ALL_PROXY",
            "NO_PROXY",
            "http_proxy",
            "https_proxy",
            "all_proxy",
            "no_proxy",
        ):
            monkeypatch.delenv(proxy_var, raising=False)

        captured_bodies = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers["Content-Length"])
                captured_bodies.append((self.path, self.rfile.read(length)))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(
                    json.dumps(
                        {
                            "segments": [
                                {"start": 0.0, "end": 1.5, "text": "Video speech."}
                            ]
                        }
                    ).encode()
                )

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        audio_path = tmp_path / "track.wav"
        audio_path.write_bytes(b"RIFF VIDEO AUDIO")
        try:
            vp = VideoModalProcessor(
                lightrag=_FakeLightRAG(),
                modal_caption_func=AsyncMock(),
                asr_mode="online",
                asr_api_key="test-only-placeholder",
                asr_base_url=f"http://127.0.0.1:{server.server_port}/v1",
            )
            segments = vp.audio_processor.transcribe(str(audio_path))
            assert segments == [{"start": 0.0, "end": 1.5, "text": "Video speech."}]
            assert captured_bodies[0][0] == "/v1/audio/transcriptions"
            assert b'name="model"\r\n\r\nwhisper-1' in captured_bodies[0][1]
            assert b'name="model"\r\n\r\nbase' not in captured_bodies[0][1]
        finally:
            server.shutdown()
            worker.join()
            server.server_close()

    def test_raganything_video_only_online_asr_uses_whisper_1(
        self, tmp_path, monkeypatch
    ):
        from raganything.config import RAGAnythingConfig
        from raganything.raganything import RAGAnything

        self._clear_asr_env(monkeypatch)
        monkeypatch.setattr(
            "raganything.modalprocessors_video.importlib.util.find_spec",
            lambda name: None if name == "faster_whisper" else object(),
        )
        cfg = RAGAnythingConfig(
            working_dir=str(tmp_path / "rag_storage"),
            enable_audio_processing=False,
            enable_video_processing=True,
            asr_mode="online",
            asr_api_key="sk-online",
        )
        rag = RAGAnything(
            lightrag=_FakeLightRAG(tokenizer=MagicMock()),
            llm_model_func=AsyncMock(),
            vision_model_func=AsyncMock(),
            config=cfg,
        )
        rag.finalize_storages = AsyncMock()
        rag._initialize_processors()
        assert "audio" not in rag.modal_processors
        assert "video" in rag.modal_processors
        assert rag.modal_processors["video"].audio_processor.asr_model == "whisper-1"
