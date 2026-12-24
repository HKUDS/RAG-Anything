"""Regression tests for parse-cache file identity."""

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from raganything.callbacks import CallbackManager
from raganything.processor import ProcessorMixin
from raganything.parser import DoclingParser, MineruParser, PaddleOCRParser


class _Logger:
    def debug(self, *args, **kwargs):
        pass

    def info(self, *args, **kwargs):
        pass

    def warning(self, *args, **kwargs):
        pass

    def error(self, *args, **kwargs):
        pass


class _MemoryCache:
    def __init__(self):
        self.entries = {}

    async def get_by_id(self, key):
        return self.entries.get(key)

    async def upsert(self, entries):
        self.entries.update(entries)

    async def index_done_callback(self):
        pass


class _TextParser:
    def __init__(self):
        self.calls = 0

    def parse_document(self, file_path, **kwargs):
        self.calls += 1
        return [{"type": "text", "text": Path(file_path).read_text(encoding="utf-8")}]


class _Processor(ProcessorMixin):
    pass


def _make_processor(tmp_path):
    processor = _Processor()
    processor.config = SimpleNamespace(
        parser="test",
        parser_output_dir=str(tmp_path / "output"),
        parse_method="auto",
        display_content_stats=False,
        use_full_path=False,
    )
    processor.logger = _Logger()
    processor.parse_cache = _MemoryCache()
    processor.doc_parser = _TextParser()
    return processor


@pytest.mark.asyncio
async def test_parse_cache_reuses_unchanged_file(tmp_path):
    processor = _make_processor(tmp_path)
    document = tmp_path / "document.txt"
    document.write_text("alpha", encoding="utf-8")

    first_result = await processor.parse_document(str(document))
    second_result = await processor.parse_document(str(document))

    assert processor.doc_parser.calls == 1
    assert second_result == first_result


@pytest.mark.asyncio
async def test_parse_cache_forwards_all_custom_parser_options(tmp_path):
    class CustomParser:
        def parse_document(self, file_path, output_base, legacy_cache_key, **kwargs):
            return [{"type": "text", "text": f"{output_base}-{legacy_cache_key}"}]

    processor = _make_processor(tmp_path)
    processor.doc_parser = CustomParser()
    document = tmp_path / "document.txt"
    document.write_text("source document", encoding="utf-8")

    content, _ = await processor.parse_document(
        str(document), output_base="backend", legacy_cache_key="version"
    )

    assert content == [{"type": "text", "text": "backend-version"}]


@pytest.mark.asyncio
async def test_unresolvable_output_directory_preserves_parse_error_callback(tmp_path):
    class FailingParser:
        def parse_document(self, **kwargs):
            raise OSError("parser could not create the output directory")

    processor = _make_processor(tmp_path)
    processor.doc_parser = FailingParser()
    processor.callback_manager = CallbackManager()
    processor.callback_manager.enable_event_log()
    document = tmp_path / "document.txt"
    document.write_text("source document", encoding="utf-8")
    output = tmp_path / "loop"
    try:
        output.symlink_to(output, target_is_directory=True)
    except OSError:
        pytest.skip("This platform does not allow symbolic link creation")

    with pytest.raises(OSError, match="parser could not create"):
        await processor.parse_document(str(document), output_dir=output)

    assert [event.event_type for event in processor.callback_manager.event_log] == [
        "on_parse_start",
        "on_parse_error",
    ]


@pytest.mark.asyncio
async def test_table_continuation_setting_invalidates_parse_cache(tmp_path):
    processor = _make_processor(tmp_path)
    document = tmp_path / "report.txt"
    document.write_text("Report", encoding="utf-8")
    await processor.parse_document(str(document))
    processor.config.merge_continued_tables = True
    await processor.parse_document(str(document))
    await processor.parse_document(str(document))
    assert processor.doc_parser.calls == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "option,first,second",
    [
        ("allow_ocr", True, False),
        ("tables", True, False),
        ("table_mode", "fast", "accurate"),
        ("artifacts_path", Path("models-a"), Path("models-b")),
    ],
)
async def test_docling_options_invalidate_parse_cache(
    tmp_path, monkeypatch, option, first, second
):
    processor = _make_processor(tmp_path)
    processor.config.parser = "docling"
    processor.doc_parser = DoclingParser()
    converted = []

    def convert(input_path, output_dir, file_stem, **kwargs):
        converted.append(kwargs[option])
        return {
            "body": {"children": [{"$ref": "#/texts/0"}]},
            "texts": [{"label": "text", "orig": str(kwargs[option])}],
        }

    monkeypatch.setattr(processor.doc_parser, "_run_docling_python", convert)
    document = tmp_path / "document.pdf"
    document.write_bytes(b"synthetic document for a stubbed converter")
    first_result = await processor.parse_document(str(document), **{option: first})
    second_result = await processor.parse_document(str(document), **{option: second})
    repeated_value = str(second) if isinstance(second, Path) else second
    repeated_result = await processor.parse_document(
        str(document), **{option: repeated_value}
    )

    assert converted == [first, second]
    assert first_result[0][0]["text"] == str(first)
    assert second_result[0][0]["text"] == str(second)
    assert first_result[1] != second_result[1]
    assert repeated_result == second_result


@pytest.mark.asyncio
async def test_parse_cache_invalidates_when_content_changes_with_preserved_mtime(
    tmp_path,
):
    processor = _make_processor(tmp_path)
    document = tmp_path / "document.txt"
    document.write_text("alpha", encoding="utf-8")
    original_stat = document.stat()

    first_content, first_doc_id = await processor.parse_document(str(document))

    document.write_text("bravo", encoding="utf-8")
    os.utime(
        document,
        ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns),
    )

    second_content, second_doc_id = await processor.parse_document(str(document))

    assert processor.doc_parser.calls == 2
    assert first_content != second_content
    assert first_doc_id != second_doc_id
    assert second_content == [{"type": "text", "text": "bravo"}]


@pytest.mark.asyncio
async def test_paddleocr_cls_invalidates_parse_cache(tmp_path, monkeypatch):
    processor = _make_processor(tmp_path)
    processor.config.parser = "paddleocr"
    processor.doc_parser = PaddleOCRParser()
    recognized = []

    def ocr_input(input_data, lang=None, cls_enabled=True):
        recognized.append(cls_enabled)
        return [f"angle classifier: {cls_enabled}"]

    monkeypatch.setattr(processor.doc_parser, "_ocr_input", ocr_input)
    image = tmp_path / "scan.png"
    image.write_bytes(b"synthetic image for a stubbed OCR engine")

    first = await processor.parse_document(str(image), cls=True)
    second = await processor.parse_document(str(image), cls=False)
    repeated = await processor.parse_document(str(image), cls=False)

    assert recognized == [True, False]
    assert first[0][0]["text"] == "angle classifier: True"
    assert second[0][0]["text"] == "angle classifier: False"
    assert repeated == second


@pytest.mark.asyncio
async def test_mineru_vlm_url_invalidates_parse_cache_without_persisting_it(
    tmp_path, monkeypatch
):
    processor = _make_processor(tmp_path)
    processor.config.parser = "mineru"
    processor.doc_parser = MineruParser()
    servers = []

    def run_mineru(input_path, output_dir, method="auto", vlm_url=None, **kwargs):
        servers.append(vlm_url)
        stem = Path(input_path).stem
        out = Path(output_dir) / stem / "vlm"
        out.mkdir(parents=True, exist_ok=True)
        (out / f"{stem}_content_list.json").write_text(
            json.dumps([{"type": "text", "text": f"parsed by {vlm_url}"}]),
            encoding="utf-8",
        )

    monkeypatch.setattr(processor.doc_parser, "_run_mineru_command", run_mineru)
    document = tmp_path / "document.pdf"
    document.write_bytes(b"synthetic document for a stubbed MinerU run")
    first_server = "http://user:secret-a@vlm-a:30000"
    second_server = "http://user:secret-b@vlm-b:30000"
    options = {"backend": "vlm-http-client"}

    first = await processor.parse_document(
        str(document), vlm_url=first_server, **options
    )
    second = await processor.parse_document(
        str(document), vlm_url=second_server, **options
    )
    repeated = await processor.parse_document(
        str(document), vlm_url=second_server, **options
    )

    assert servers == [first_server, second_server]
    assert first[0][0]["text"] == f"parsed by {first_server}"
    assert second[0][0]["text"] == f"parsed by {second_server}"
    assert repeated == second
    persisted = json.dumps(
        [entry["parse_config"] for entry in processor.parse_cache.entries.values()]
    )
    assert "secret" not in persisted and "vlm-a" not in persisted


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "media_type,path_field",
    [
        ("image", "img_path"),
        ("table", "table_img_path"),
        ("table", "table_img_paths"),
        ("equation", "equation_img_path"),
        ("audio", "audio_path"),
        ("video", "video_path"),
    ],
)
@pytest.mark.parametrize("missing_parent", [False, True])
async def test_parse_cache_recreates_missing_media(
    tmp_path, media_type, path_field, missing_parent
):
    processor = _make_processor(tmp_path)
    document = tmp_path / "document.txt"
    document.write_text("source document", encoding="utf-8")
    asset = tmp_path / "output" / "asset.bin"

    class AssetParser:
        calls = 0

        def parse_document(self, file_path, **kwargs):
            self.calls += 1
            asset.parent.mkdir(parents=True, exist_ok=True)
            asset.write_bytes(b"parsed media")
            return [
                {
                    "type": media_type,
                    path_field: [str(asset)]
                    if path_field == "table_img_paths"
                    else str(asset),
                    path_field + "_public_url": "https://cdn.example.com/asset.bin",
                }
            ]

    processor.doc_parser = AssetParser()
    first = await processor.parse_document(str(document))
    assert await processor.parse_document(str(document)) == first
    assert processor.doc_parser.calls == 1

    asset.unlink()
    if missing_parent:
        asset.parent.rmdir()

    restored = await processor.parse_document(str(document))

    assert asset.is_file()
    assert processor.doc_parser.calls == 2
    assert restored == first
    assert await processor.parse_document(str(document)) == restored
    assert processor.doc_parser.calls == 2


@pytest.fixture
def mineru_figure(tmp_path, monkeypatch):
    processor = _make_processor(tmp_path)
    processor.config.parser = "mineru"
    processor.doc_parser = MineruParser()
    calls = []

    def run_mineru(input_path, output_dir, method="auto", **kwargs):
        calls.append(input_path)
        stem = Path(input_path).stem
        out = Path(output_dir) / stem / method
        (out / "images").mkdir(parents=True, exist_ok=True)
        (out / "images" / "figure.png").write_bytes(b"parsed image")
        (out / f"{stem}_content_list.json").write_text(
            json.dumps([{"type": "image", "img_path": "images/figure.png"}]),
            encoding="utf-8",
        )

    monkeypatch.setattr(processor.doc_parser, "_run_mineru_command", run_mineru)
    document = tmp_path / "document.pdf"
    document.write_bytes(b"synthetic PDF for a stubbed MinerU process")
    return processor, document, calls


@pytest.mark.asyncio
async def test_mineru_parse_cache_recreates_removed_image(mineru_figure):
    processor, document, calls = mineru_figure
    first = await processor.parse_document(str(document))
    image = Path(first[0][0]["img_path"])
    assert image.is_file()
    assert await processor.parse_document(str(document)) == first
    assert len(calls) == 1

    image.unlink()
    restored = await processor.parse_document(str(document))

    assert image.is_file()
    assert restored == first
    assert len(calls) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("legacy_cache", [False, True])
async def test_mineru_parse_cache_honors_output_directory(
    mineru_figure, tmp_path, monkeypatch, legacy_cache
):
    processor, document, calls = mineru_figure
    monkeypatch.chdir(tmp_path)

    first = await processor.parse_document(str(document))
    first_image = Path(first[0][0]["img_path"])
    default_dir = tmp_path / "output"
    assert first_image.is_relative_to(default_dir)
    assert first_image.is_file()
    if legacy_cache:
        # Simulate a persisted entry written before the directory was part of the key.
        (entry,) = processor.parse_cache.entries.values()
        legacy_key = processor._generate_cache_key(document)
        processor.parse_cache.entries = {legacy_key: entry}
    assert await processor.parse_document(str(document)) == first

    second_dir = tmp_path / "another-output"
    second = await processor.parse_document(str(document), output_dir="another-output")
    second_image = Path(second[0][0]["img_path"])
    assert second_image.is_relative_to(second_dir)
    assert second_image.is_file()
    assert first_image.is_file()
    assert (
        await processor.parse_document(str(document), output_dir=second_dir) == second
    )
    assert await processor.parse_document(str(document)) == first
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_cached_mineru_figure_uses_current_public_url(mineru_figure, monkeypatch):
    processor, document, calls = mineru_figure
    monkeypatch.setenv("RAGANYTHING_PUBLIC_ASSET_STRIP_PREFIX", str(document.parent))
    monkeypatch.setenv("RAGANYTHING_PUBLIC_ASSET_BASE_URL", "https://old.example")
    first, doc_id = await processor.parse_document(str(document))
    path = Path(first[0]["img_path"])
    relative = path.relative_to(document.parent).as_posix()
    assert first[0]["img_path_public_url"] == f"https://old.example/{relative}"

    monkeypatch.setenv("RAGANYTHING_PUBLIC_ASSET_BASE_URL", "https://new.example")
    updated, updated_id = await processor.parse_document(str(document))
    assert updated[0]["img_path_public_url"] == f"https://new.example/{relative}"
    assert first[0]["img_path_public_url"] == f"https://old.example/{relative}"

    monkeypatch.setenv("RAGANYTHING_PUBLIC_ASSET_STRIP_PREFIX", str(path.parent))
    remapped, _ = await processor.parse_document(str(document))
    assert remapped[0]["img_path_public_url"] == "https://new.example/figure.png"

    monkeypatch.delenv("RAGANYTHING_PUBLIC_ASSET_BASE_URL")
    monkeypatch.delenv("RAGANYTHING_PUBLIC_ASSET_STRIP_PREFIX")
    local, local_id = await processor.parse_document(str(document))
    assert "img_path_public_url" not in local[0]
    assert updated[0]["img_path"] == local[0]["img_path"] == str(path)
    assert updated_id == local_id == doc_id
    assert len(calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "media_path",
    [
        "https://cdn.example.com/figure.png",
        "http://cdn.example.com/figure.png",
        "s3://bucket/figure.png",
    ],
)
async def test_parse_cache_preserves_remote_media_references(tmp_path, media_path):
    processor = _make_processor(tmp_path)
    document = tmp_path / "document.txt"
    document.write_text("source document", encoding="utf-8")

    class RemoteParser:
        calls = 0

        def parse_document(self, file_path, **kwargs):
            self.calls += 1
            return [{"type": "image", "img_path": media_path}]

    processor.doc_parser = RemoteParser()
    first = await processor.parse_document(str(document))

    assert await processor.parse_document(str(document)) == first
    assert processor.doc_parser.calls == 1


@pytest.mark.asyncio
async def test_direct_markdown_cache_preserves_local_image_paths(tmp_path, monkeypatch):
    processor = _make_processor(tmp_path)
    processor.config.parser = "mineru"
    processor.doc_parser = MineruParser()
    monkeypatch.setenv("RAGANYTHING_PUBLIC_ASSET_BASE_URL", "https://assets.example")
    monkeypatch.setenv("RAGANYTHING_PUBLIC_ASSET_STRIP_PREFIX", str(tmp_path))
    image = tmp_path / "figure.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(16))
    document = tmp_path / "example.md"
    document.write_text("![Figure](figure.png?v=2#chart)", encoding="utf-8")

    first, doc_id = await processor.parse_document(str(document))
    assert first[0]["img_path"] == str(image)
    assert "img_path_public_url" not in first[0]
    assert await processor.parse_document(str(document)) == (first, doc_id)
