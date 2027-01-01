"""Captions and footnotes of code, charts, audio and video must reach their chunks."""

import json

import pytest

from raganything.mineru_content import convert_mineru_content_list_v2
from raganything.modalprocessors_audio import AudioModalProcessor
from raganything.modalprocessors_video import VideoModalProcessor
from raganything.processor import ProcessorMixin
from raganything.utils import separate_content


def _mineru_v2_item(block_type):
    def spans(text):
        return [{"type": "text", "content": text}]

    content = {
        f"{block_type}_content": spans("for d in docs: score(d)"),
        f"{block_type}_caption": spans("Algorithm 1: Rank fusion"),
        f"{block_type}_footnote": spans("k is set to 60"),
    }
    blocks = convert_mineru_content_list_v2(
        [[{"type": block_type, "content": content}]]
    )
    _, [item] = separate_content(blocks)
    return item


CASES = [
    pytest.param(
        _mineru_v2_item("code"),
        "Captions: Algorithm 1: Rank fusion\nFootnotes: k is set to 60\n",
        id="code",
    ),
    pytest.param(
        _mineru_v2_item("algorithm"),
        "Captions: Algorithm 1: Rank fusion\nFootnotes: k is set to 60\n",
        id="algorithm",
    ),
    pytest.param(
        {
            "type": "chart",
            "content": "Q1 20; Q2 35",
            "chart_caption": ["Revenue", "by quarter"],
            "chart_footnote": ["USD millions"],
        },
        "Captions: Revenue, by quarter\nFootnotes: USD millions\n",
        id="chart-without-picture",
    ),
    pytest.param(
        {
            "type": "audio",
            "audio_path": "call.wav",
            "audio_caption": ["Q3 call"],
            "_window_meta": {"part": 2, "total": 2},
        },
        "Captions: Q3 call\n",
        id="audio",
    ),
    pytest.param(
        {"type": "video", "video_path": "demo.mp4", "video_footnote": "Take 2"},
        "Footnotes: Take 2\n",
        id="video",
    ),
]


@pytest.mark.parametrize(("item", "lines"), CASES)
def test_chunk_contains_captions_and_footnotes(item, lines):
    apply = ProcessorMixin()._apply_chunk_template
    chunk = apply(item["type"], item, "Described.")

    assert chunk.count(lines) == 1
    bare = {k: v for k, v in item.items() if not k.endswith(("_caption", "_footnote"))}
    assert chunk.replace(lines, "") == apply(item["type"], bare, "Described.")


def test_captions_follow_the_content():
    item = _mineru_v2_item("algorithm")

    assert ProcessorMixin()._apply_chunk_template("code", item, "Described.") == (
        "[Page 1]\nCode Content Analysis:\nContent: for d in docs: score(d)\n"
        "Captions: Algorithm 1: Rank fusion\nFootnotes: k is set to 60\n\n"
        "Analysis: Described."
    )


@pytest.mark.parametrize(("item", "lines"), CASES)
def test_compact_extraction_text_contains_captions_and_footnotes(item, lines):
    text = ProcessorMixin()._modal_description_only_text(
        {
            "content_type": item["type"],
            "original_item": item,
            "description": "Described.",
        }
    )

    assert text == f"[{item['type']}]\n{lines}Described."


@pytest.mark.parametrize(
    "captions",
    [
        {},
        {
            "audio_caption": [],
            "video_caption": "",
            "code_caption": [None],
            "chart_caption": [None],
        },
    ],
)
def test_chunks_without_captions_are_unchanged(captions):
    apply = ProcessorMixin()._apply_chunk_template

    audio = {"audio_path": "call.wav", "page_idx": 0, **captions}
    assert apply("audio", audio, "Hello.") == (
        "[Page 1]\n[Audio Content]\nSource: call.wav\nTranscription:\nHello."
    )
    video = {"video_path": "demo.mp4", "page_idx": 0, **captions}
    assert apply("video", video, "Hello.") == (
        "[Page 1]\n[Video Content]\nSource: demo.mp4\nAnalysis:\nHello."
    )
    assert apply("code", {"content": "x = 1", **captions}, "Sets x.") == (
        "Code Content Analysis:\nContent: x = 1\n\nAnalysis: Sets x."
    )
    assert apply("chart", {"content": "Q1 20", **captions}, "Rises.") == (
        "Chart Content Analysis:\nContent: Q1 20\n\nAnalysis: Rises."
    )


def test_item_that_is_stored_whole_does_not_repeat_its_caption():
    item = {"type": "code", "code_body": "x = 1", "code_caption": ["Listing 1"]}

    chunk = ProcessorMixin()._apply_chunk_template("code", item, "Sets x.")

    assert chunk.count("Listing 1") == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("processor_class", "kind"),
    [(AudioModalProcessor, "audio"), (VideoModalProcessor, "video")],
)
async def test_single_item_path_stores_the_caption(processor_class, kind, monkeypatch):
    processor = processor_class.__new__(processor_class)
    chunks = []

    async def sections(*args, **kwargs):
        entity = {"entity_name": "Recording"}
        return [
            {
                "description": f"Text {part}.",
                "entity_info": entity,
                "window_meta": {"part": part, "total": 2},
            }
            for part in (1, 2)
        ]

    async def store(chunk, entity_info, *args):
        chunks.append(chunk)
        return "Summary", {**entity_info, "chunk_id": "chunk-1"}, []

    monkeypatch.setattr(processor, "generate_chunk_sections", sections)
    monkeypatch.setattr(processor, "_create_entity_and_chunk", store)

    item = {f"{kind}_path": "recording", f"{kind}_caption": ["Q3 call"]}
    for content in (item, json.dumps(item), "recording"):
        await processor.process_multimodal_content(content, kind)

    line = "Captions: Q3 call\n"
    assert [chunk.count(line) for chunk in chunks] == [1, 1, 1, 1, 0, 0]
    assert [chunk.replace(line, "") for chunk in chunks] == chunks[4:] * 3
