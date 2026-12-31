from unittest.mock import AsyncMock, MagicMock

import pytest

from raganything.config import RAGAnythingConfig
from raganything.raganything import RAGAnything


def test_extract_multimodal_citations():
    """Test extracting image and table image citations from context text."""
    config = RAGAnythingConfig()
    rag = RAGAnything(config=config)

    text = """
    Here is an analysis:
    Image Path: /workspace/images/chart.png
    Some explanation here.
    Table Image Path: /workspace/images/table1.png
    Image Path: /workspace/images/chart.png
    image_path: /workspace/images/photo.jpg
    """

    citations = rag.extract_multimodal_citations(text)
    assert len(citations) == 3
    paths = [c["path"] for c in citations]
    assert "/workspace/images/chart.png" in paths
    assert "/workspace/images/table1.png" in paths
    assert "/workspace/images/photo.jpg" in paths

    types = {c["path"]: c["type"] for c in citations}
    assert types["/workspace/images/chart.png"] == "image"
    assert types["/workspace/images/table1.png"] == "table_image"


@pytest.mark.asyncio
async def test_aquery_default_returns_string(tmp_path):
    """Test that default return_multimodal_context=False returns plain string."""
    config = RAGAnythingConfig(working_dir=str(tmp_path / "rag_storage"))
    mock_lightrag = MagicMock()
    mock_lightrag.aquery = AsyncMock(return_value="Plain text answer.")

    rag = RAGAnything(
        config=config,
        lightrag=mock_lightrag,
        llm_model_func=AsyncMock(return_value="mock answer"),
    )
    rag.finalize_storages = AsyncMock()
    rag.vision_model_func = None  # disable VLM path

    result = await rag.aquery("What is the revenue?")
    assert isinstance(result, str)
    assert result == "Plain text answer."


@pytest.mark.asyncio
async def test_aquery_return_multimodal_context(tmp_path):
    """Test that return_multimodal_context=True returns dictionary with response and citations."""
    config = RAGAnythingConfig(working_dir=str(tmp_path / "rag_storage"))
    mock_lightrag = MagicMock()
    answer_text = "Revenue grew 20% as shown in Image Path: /data/output/growth.png"
    mock_lightrag.aquery = AsyncMock(return_value=answer_text)

    rag = RAGAnything(
        config=config,
        lightrag=mock_lightrag,
        llm_model_func=AsyncMock(return_value="mock answer"),
    )
    rag.finalize_storages = AsyncMock()
    rag.vision_model_func = None  # disable VLM path

    result = await rag.aquery("What is the revenue?", return_multimodal_context=True)
    assert isinstance(result, dict)
    assert result["response"] == answer_text
    assert len(result["multimodal_context"]) == 1
    assert result["multimodal_context"][0]["path"] == "/data/output/growth.png"
    assert result["multimodal_context"][0]["type"] == "image"


@pytest.mark.parametrize("language", ["en", "zh", "zh-tw"])
@pytest.mark.parametrize("encoded", [False, True])
def test_table_chunk_cites_first_and_following_pages_as_tables(language, encoded):
    import json
    from raganything.prompt_manager import prompt_templates_for_language
    from raganything.query import QueryMixin

    table = prompt_templates_for_language(language)["table_chunk"].format(
        table_img_path="/page 1.png\nTable Image Path: /page 2.png",
        table_caption="Revenue",
        table_body="",
        table_footnote="",
        enhanced_caption="",
    )
    content = f"{table}\nImage Path: /chart.png"
    context = json.dumps({"content": content}) if encoded else content
    assert QueryMixin().extract_multimodal_citations(context) == [
        {"type": "table_image", "path": "/page 1.png"},
        {"type": "table_image", "path": "/page 2.png"},
        {"type": "image", "path": "/chart.png"},
    ]


def test_mixed_citation_sources_keep_order_and_deduplicate():
    import json

    from raganything.query import QueryMixin

    image_a = "Image Path: /docs/A.png"
    image_b = "Image Path: /docs/B.png"
    context = "\n".join(
        [
            image_a,
            json.dumps({"content": image_b + "\nCaption: B"}),
            json.dumps({"description": image_a}),
            "Table Image Path: /docs/C.png",
        ]
    )
    assert QueryMixin().extract_multimodal_citations(context) == [
        {"type": "image", "path": "/docs/A.png"},
        {"type": "image", "path": "/docs/B.png"},
        {"type": "table_image", "path": "/docs/C.png"},
    ]


def test_invalid_escape_does_not_hide_other_citation_fields():
    from raganything.query import QueryMixin

    context = "\n".join(
        [
            "Image Path: /docs/before.png",
            r'{"description": "pattern \d+", "content": "Image Path: /docs/chart.png"}',
            "Table Image Path: /docs/after.png",
        ]
    )
    assert QueryMixin().extract_multimodal_citations(context) == [
        {"type": "image", "path": "/docs/before.png"},
        {"type": "image", "path": "/docs/chart.png"},
        {"type": "table_image", "path": "/docs/after.png"},
    ]


@pytest.mark.parametrize("encoded", [False, True])
@pytest.mark.parametrize("separator", ["\n", "\t", "\f", "\x1f"])
def test_citation_paths_keep_punctuation_and_json_escapes(encoded, separator):
    import json
    from raganything.query import QueryMixin

    path = '/tmp/quarterly report, draft#2 "final".png'
    content = f"Image Path: {path}{separator}Description: a chart"
    context = json.dumps({"content": content}) if encoded else content
    assert QueryMixin().extract_multimodal_citations(context) == [
        {"type": "image", "path": path}
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("vlm", [False, True])
async def test_citations_come_from_retrieval_with_a_consistent_stream_shape(
    tmp_path, stream, vlm
):
    async def tokens():
        yield "The answer is 42."

    response = tokens() if stream else "The answer is 42."
    backend = MagicMock()
    context = (
        r'Example configuration: "content": "C:\docs\manual"'
        "\nImage Path: /missing/source, figure#1.png\nDescription: source"
    )
    backend.aquery = AsyncMock(side_effect=[context, response])
    rag = RAGAnything(
        config=RAGAnythingConfig(working_dir=str(tmp_path)),
        lightrag=backend,
        vision_model_func=AsyncMock() if vlm else None,
    )
    rag.finalize_storages = AsyncMock()
    rag._ensure_lightrag_initialized = AsyncMock(return_value={"success": True})
    result = await rag.aquery("Question", return_multimodal_context=True, stream=stream)
    assert result["multimodal_context"] == [
        {"type": "image", "path": "/missing/source, figure#1.png"}
    ]
    assert result["vision_input_images"] == []
    if vlm:
        rag.vision_model_func.assert_not_awaited()
    assert (
        "".join([part async for part in result["response"]])
        if stream
        else result["response"]
    ) == "The answer is 42."


def test_sync_query_return_multimodal_context(tmp_path):
    """Test synchronous query method with return_multimodal_context=True."""
    config = RAGAnythingConfig(working_dir=str(tmp_path / "rag_storage"))
    mock_lightrag = MagicMock()
    mock_lightrag.aquery = AsyncMock(
        return_value="Chart analysis with Image Path: /output/chart.jpg"
    )

    rag = RAGAnything(
        config=config,
        lightrag=mock_lightrag,
        llm_model_func=AsyncMock(return_value="mock answer"),
    )
    rag.finalize_storages = AsyncMock()
    rag.vision_model_func = None

    result = rag.query("Test question", return_multimodal_context=True)
    assert isinstance(result, dict)
    assert result["response"] == "Chart analysis with Image Path: /output/chart.jpg"
    assert len(result["multimodal_context"]) == 1
    assert result["multimodal_context"][0]["path"] == "/output/chart.jpg"
    assert result["multimodal_context"][0]["type"] == "image"
