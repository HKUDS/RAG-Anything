import asyncio
import hashlib
import importlib.util
import json
import shutil
import sys
import threading
import time
import types
from pathlib import Path

import pytest


class FakeParser:
    OFFICE_FORMATS = {".docx"}
    IMAGE_FORMATS = {".png"}
    TEXT_FORMATS = {".txt", ".md"}

    def __init__(self):
        self.processed_files = []

    def check_installation(self):
        return True

    def parse_document(self, file_path, output_dir, method="auto", **kwargs):
        self.processed_files.append(file_path)
        Path(output_dir).mkdir(parents=True, exist_ok=True)
        return [{"type": "text", "text": Path(file_path).read_text()}]


def _load_batch_parser_module(monkeypatch):
    fake_parser = FakeParser()
    repo_root = Path(__file__).parents[1]

    package = types.ModuleType("raganything")
    package.__path__ = [str(repo_root / "raganything")]
    parser_module = types.ModuleType("raganything.parser")
    parser_module.get_parser = lambda parser_type: fake_parser

    monkeypatch.setitem(sys.modules, "raganything", package)
    monkeypatch.setitem(sys.modules, "raganything.parser", parser_module)
    sys.modules.pop("raganything.batch_parser", None)

    spec = importlib.util.spec_from_file_location(
        "raganything.batch_parser",
        repo_root / "raganything" / "batch_parser.py",
    )
    batch_parser_module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "raganything.batch_parser", batch_parser_module)
    spec.loader.exec_module(batch_parser_module)

    return batch_parser_module, fake_parser


def _make_batch_parser(monkeypatch):
    batch_parser_module, fake_parser = _load_batch_parser_module(monkeypatch)

    batch_parser = batch_parser_module.BatchParser(
        parser_type="fake",
        max_workers=1,
        show_progress=False,
        skip_installation_check=True,
    )
    return batch_parser, fake_parser


@pytest.mark.parametrize("extension", [".html", ".HTM", ".xhtml"])
@pytest.mark.parametrize("use_directory", [False, True])
def test_docling_batch_processes_html(monkeypatch, tmp_path, extension, use_directory):
    batch_parser, _ = _make_batch_parser(monkeypatch)
    module_path = Path(__file__).parents[1] / "raganything" / "parser.py"
    spec = importlib.util.spec_from_file_location("_batch_html_parser", module_path)
    parser_module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(parser_module)
    parser = parser_module.DoclingParser()
    converted = []

    def convert(input_path, output_dir, file_stem, **kwargs):
        converted.append(Path(input_path).read_text(encoding="utf-8"))
        return {
            "body": {"children": [{"$ref": "#/texts/0"}]},
            "texts": [{"label": "text", "orig": "A document"}],
        }

    monkeypatch.setattr(parser, "_run_docling_python", convert)
    batch_parser.parser = parser
    source_dir = tmp_path / "documents"
    source_dir.mkdir()
    source = source_dir / f"document{extension}"
    source.write_text("<p>A document</p>", encoding="utf-8")

    result = batch_parser.process_batch(
        [str(source_dir if use_directory else source)], str(tmp_path / "output")
    )

    assert result.successful_files == [str(source)]
    assert result.failed_files == []
    assert converted == ["<p>A document</p>"]


def test_batch_does_not_add_html_for_parsers_without_support(monkeypatch, tmp_path):
    batch_parser, fake_parser = _make_batch_parser(monkeypatch)
    source = tmp_path / "document.html"
    source.write_text("<p>A document</p>", encoding="utf-8")

    result = batch_parser.process_batch([str(source)], str(tmp_path / "output"))

    assert result.total_files == 0
    assert fake_parser.processed_files == []


def test_cli_can_disable_recursive_scan(monkeypatch, tmp_path):
    batch_parser_module, _ = _load_batch_parser_module(monkeypatch)
    captured = {}

    class FakeResult:
        successful_files = []
        failed_files = []
        skipped_files = []

        @staticmethod
        def summary():
            return "Batch processing results"

    class FakeBatchParser:
        def __init__(self, **kwargs):
            pass

        def process_batch(self, **kwargs):
            captured.update(kwargs)
            return FakeResult()

    monkeypatch.setattr(batch_parser_module, "BatchParser", FakeBatchParser)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "raganything.batch_parser",
            str(tmp_path / "docs"),
            "--output",
            str(tmp_path / "output"),
            "--no-recursive",
        ],
    )

    assert batch_parser_module.main() == 0
    assert captured["recursive"] is False


def test_incremental_batch_skips_unchanged_files(monkeypatch, tmp_path):
    batch_parser, fake_parser = _make_batch_parser(monkeypatch)
    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    first_doc = docs_dir / "a.txt"
    second_doc = docs_dir / "b.txt"
    first_doc.write_text("alpha", encoding="utf-8")
    second_doc.write_text("beta", encoding="utf-8")
    output_dir = tmp_path / "out"

    first_result = batch_parser.process_batch(
        [str(docs_dir)],
        str(output_dir),
        incremental=True,
    )

    assert set(first_result.successful_files) == {str(first_doc), str(second_doc)}
    assert first_result.skipped_files == []
    assert set(fake_parser.processed_files) == {str(first_doc), str(second_doc)}

    fake_parser.processed_files.clear()
    second_result = batch_parser.process_batch(
        [str(docs_dir)],
        str(output_dir),
        incremental=True,
    )

    assert second_result.successful_files == []
    assert set(second_result.skipped_files) == {str(first_doc), str(second_doc)}
    assert second_result.success_rate == 100.0
    assert fake_parser.processed_files == []

    first_doc.write_text("alpha changed", encoding="utf-8")
    third_result = batch_parser.process_batch(
        [str(docs_dir)],
        str(output_dir),
        incremental=True,
    )

    assert third_result.successful_files == [str(first_doc)]
    assert third_result.skipped_files == [str(second_doc)]
    assert fake_parser.processed_files == [str(first_doc)]


@pytest.mark.parametrize("dry_run", [False, True])
def test_incremental_batch_excludes_nested_parser_output(
    monkeypatch, tmp_path, dry_run
):
    batch_parser, fake_parser = _make_batch_parser(monkeypatch)
    input_dir = tmp_path / "documents"
    input_dir.mkdir()
    source = input_dir / "source.txt"
    source.write_text("Source document", encoding="utf-8")
    output = input_dir / "generated" / "parsed"
    parse_document = fake_parser.parse_document

    def parse_with_output(file_path, output_dir, **kwargs):
        content = parse_document(file_path, output_dir, **kwargs)
        (Path(output_dir) / "result.md").write_text("Parsed output", encoding="utf-8")
        return content

    monkeypatch.setattr(fake_parser, "parse_document", parse_with_output)
    first = batch_parser.process_batch([str(input_dir)], str(output), incremental=True)
    assert first.successful_files == [str(source)]
    (artifact,) = output.rglob("result.md")

    new_source = output.parent / "new-source.md"
    new_source.write_text("Another source document", encoding="utf-8")
    second = batch_parser.process_batch(
        [str(input_dir)], str(output), incremental=True, dry_run=dry_run
    )

    assert second.total_files == 2
    assert second.successful_files == [str(new_source)]
    assert second.skipped_files == [str(source)]

    explicit = batch_parser.process_batch(
        [str(input_dir), str(artifact)], str(output), dry_run=True
    )
    assert set(explicit.successful_files) == {
        str(source),
        str(new_source),
        str(artifact),
    }


def test_recursive_batch_excludes_output_directory_with_different_case(
    monkeypatch, tmp_path
):
    batch_parser, _ = _make_batch_parser(monkeypatch)
    input_dir = tmp_path / "Documents"
    output = input_dir / "Generated"
    output.mkdir(parents=True)
    (output / "parser-result.md").write_text("Parsed output", encoding="utf-8")
    source = input_dir / "source.txt"
    source.write_text("Source document", encoding="utf-8")
    output_alias = tmp_path / "documents" / "generated"
    if not output_alias.is_dir() or not output_alias.samefile(output):
        pytest.skip("This test needs a case-insensitive filesystem")

    result = batch_parser.process_batch(
        [str(input_dir)], str(output_alias), dry_run=True
    )

    assert result.successful_files == [str(source)]


def test_process_batch_respects_subclass_discovery_override(monkeypatch, tmp_path):
    module, _ = _load_batch_parser_module(monkeypatch)
    source = tmp_path / "source.txt"
    source.write_text("Source document", encoding="utf-8")

    class CustomBatchParser(module.BatchParser):
        def filter_supported_files(self, file_paths, recursive=True):
            assert file_paths == [str(tmp_path)]
            assert not recursive
            return [str(source)]

    batch_parser = CustomBatchParser(show_progress=False)
    result = batch_parser.process_batch(
        [str(tmp_path)], str(tmp_path / "out"), recursive=False, dry_run=True
    )

    assert result.successful_files == [str(source)]


def test_incremental_dry_run_reports_changed_and_skipped_files(monkeypatch, tmp_path):
    batch_parser, fake_parser = _make_batch_parser(monkeypatch)
    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    first_doc = docs_dir / "a.txt"
    second_doc = docs_dir / "b.txt"
    first_doc.write_text("alpha", encoding="utf-8")
    second_doc.write_text("beta", encoding="utf-8")
    output_dir = tmp_path / "out"

    batch_parser.process_batch([str(docs_dir)], str(output_dir), incremental=True)
    fake_parser.processed_files.clear()

    first_doc.write_text("alpha changed", encoding="utf-8")
    dry_run_result = batch_parser.process_batch(
        [str(docs_dir)],
        str(output_dir),
        incremental=True,
        dry_run=True,
    )

    assert dry_run_result.dry_run is True
    assert dry_run_result.successful_files == [str(first_doc)]
    assert dry_run_result.skipped_files == [str(second_doc)]
    assert fake_parser.processed_files == []


def _seed_two_docs(tmp_path):
    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    first_doc = docs_dir / "a.txt"
    second_doc = docs_dir / "b.txt"
    first_doc.write_text("alpha", encoding="utf-8")
    second_doc.write_text("beta", encoding="utf-8")
    return docs_dir, first_doc, second_doc


@pytest.mark.parametrize("dry_run", [False, True])
def test_incremental_reprocesses_missing_output_directory(
    monkeypatch, tmp_path, dry_run
):
    batch_parser, fake_parser = _make_batch_parser(monkeypatch)
    docs_dir, first_doc, second_doc = _seed_two_docs(tmp_path)
    output_dir = tmp_path / "out"
    batch_parser.process_batch([str(docs_dir)], str(output_dir), incremental=True)
    manifest_path = batch_parser._manifest_path(str(output_dir))
    manifest_before = manifest_path.read_bytes()
    first_output = batch_parser._file_output_dir(str(output_dir), str(first_doc))
    shutil.rmtree(first_output)
    fake_parser.processed_files.clear()

    result = batch_parser.process_batch(
        [str(docs_dir)], str(output_dir), incremental=True, dry_run=dry_run
    )

    assert result.successful_files == [str(first_doc)]
    assert result.skipped_files == [str(second_doc)]
    assert result.failed_files == []
    if dry_run:
        assert fake_parser.processed_files == []
        assert not first_output.exists()
        assert manifest_path.read_bytes() == manifest_before
    else:
        assert fake_parser.processed_files == [str(first_doc)]
        assert first_output.is_dir()
        fake_parser.processed_files.clear()
        next_result = batch_parser.process_batch(
            [str(docs_dir)], str(output_dir), incremental=True
        )
        assert set(next_result.skipped_files) == {str(first_doc), str(second_doc)}
        assert fake_parser.processed_files == []


def test_incremental_skip_does_not_rehash_unchanged_files(monkeypatch, tmp_path):
    batch_parser, _ = _make_batch_parser(monkeypatch)
    docs_dir, first_doc, second_doc = _seed_two_docs(tmp_path)
    output_dir = tmp_path / "out"

    batch_parser.process_batch([str(docs_dir)], str(output_dir), incremental=True)

    # Second run: both files are unchanged, so the size+mtime fast path must
    # skip them without hashing a single byte.
    hashed = []
    real_md5 = type(batch_parser)._compute_md5

    def counting_md5(file_path):
        hashed.append(file_path)
        return real_md5(file_path)

    monkeypatch.setattr(type(batch_parser), "_compute_md5", staticmethod(counting_md5))

    result = batch_parser.process_batch(
        [str(docs_dir)], str(output_dir), incremental=True
    )

    assert set(result.skipped_files) == {str(first_doc), str(second_doc)}
    assert hashed == []


@pytest.mark.parametrize("manifest_content", [b"this is not valid json{", b"\xff\xfe"])
def test_incremental_ignores_corrupt_manifest(monkeypatch, tmp_path, manifest_content):
    batch_parser, fake_parser = _make_batch_parser(monkeypatch)
    docs_dir, first_doc, second_doc = _seed_two_docs(tmp_path)
    output_dir = tmp_path / "out"

    batch_parser.process_batch([str(docs_dir)], str(output_dir), incremental=True)

    manifest_path = output_dir / ".raganything_batch_manifest.json"
    manifest_path.write_bytes(manifest_content)
    fake_parser.processed_files.clear()

    result = batch_parser.process_batch(
        [str(docs_dir)], str(output_dir), incremental=True
    )

    # A corrupt manifest must be ignored and every file reprocessed.
    assert set(result.successful_files) == {str(first_doc), str(second_doc)}
    assert result.skipped_files == []


def test_incremental_tolerates_unreadable_file(monkeypatch, tmp_path):
    batch_parser, fake_parser = _make_batch_parser(monkeypatch)
    docs_dir, first_doc, second_doc = _seed_two_docs(tmp_path)
    output_dir = tmp_path / "out"

    batch_parser.process_batch([str(docs_dir)], str(output_dir), incremental=True)
    fake_parser.processed_files.clear()

    # Simulate one file becoming unreadable between discovery and the scan.
    real_metadata = type(batch_parser)._file_metadata

    def flaky_metadata(file_path):
        if file_path == str(first_doc):
            raise OSError("simulated unreadable file")
        return real_metadata(file_path)

    monkeypatch.setattr(
        type(batch_parser), "_file_metadata", staticmethod(flaky_metadata)
    )

    # Must not raise; the unreadable file is treated as changed (queued for
    # processing) while the other unchanged file is still skipped.
    result = batch_parser.process_batch(
        [str(docs_dir)], str(output_dir), incremental=True
    )

    assert str(first_doc) in (result.successful_files + result.failed_files)
    assert result.skipped_files == [str(second_doc)]


@pytest.mark.parametrize("incremental", [False, True])
@pytest.mark.parametrize("use_async", [False, True])
def test_dry_run_does_not_create_output_directory(
    monkeypatch, tmp_path, incremental, use_async
):
    batch_parser, fake_parser = _make_batch_parser(monkeypatch)
    docs_dir, first_doc, second_doc = _seed_two_docs(tmp_path)
    output_dir = tmp_path / "new" / "out"

    if use_async:
        result = asyncio.run(
            batch_parser.process_batch_async(
                [str(docs_dir)], str(output_dir), incremental=incremental, dry_run=True
            )
        )
    else:
        result = batch_parser.process_batch(
            [str(docs_dir)], str(output_dir), incremental=incremental, dry_run=True
        )

    assert result.dry_run is True
    assert set(result.successful_files) == {str(first_doc), str(second_doc)}
    assert result.failed_files == []
    assert fake_parser.processed_files == []
    assert not output_dir.parent.exists()


@pytest.mark.parametrize("incremental", [False, True])
def test_cli_dry_run_does_not_create_output_directory(
    monkeypatch, tmp_path, capsys, incremental
):
    module, fake_parser = _load_batch_parser_module(monkeypatch)
    docs_dir, first_doc, second_doc = _seed_two_docs(tmp_path)
    output_dir = tmp_path / "new" / "out"
    args = [
        "raganything.batch_parser",
        str(docs_dir),
        "--output",
        str(output_dir),
        "--dry-run",
        "--no-progress",
    ]
    if incremental:
        args.append("--incremental")
    monkeypatch.setattr(sys, "argv", args)

    assert module.main() == 0

    output = capsys.readouterr().out
    assert str(first_doc) in output
    assert str(second_doc) in output
    assert fake_parser.processed_files == []
    assert not output_dir.parent.exists()


def test_filter_supported_files_deduplicates_overlapping_inputs(monkeypatch, tmp_path):
    batch_parser, _ = _make_batch_parser(monkeypatch)
    docs_dir, first_doc, second_doc = _seed_two_docs(tmp_path)

    result = batch_parser.filter_supported_files(
        [str(docs_dir), str(first_doc), str(docs_dir)]
    )

    # docs_dir (listed twice) overlaps with first_doc; dedup keeps each file
    # exactly once. Compare sorted since directory glob order is not defined.
    assert sorted(result) == sorted([str(first_doc), str(second_doc)])


def test_batch_isolates_same_name_files(monkeypatch, tmp_path):
    batch_parser, fake_parser = _make_batch_parser(monkeypatch)
    batch_parser.max_workers = 2

    first_doc = tmp_path / "source_a" / "report.txt"
    second_doc = tmp_path / "source_b" / "report.txt"
    first_doc.parent.mkdir()
    second_doc.parent.mkdir()
    first_doc.write_text("from source A", encoding="utf-8")
    second_doc.write_text("from source B", encoding="utf-8")

    output_dirs = {}

    def parse_document(file_path, output_dir, method="auto", **kwargs):
        output_dirs[file_path] = output_dir
        output_path = Path(output_dir)
        output_path.mkdir(parents=True, exist_ok=True)
        (output_path / "source.txt").write_text(
            Path(file_path).read_text(encoding="utf-8"), encoding="utf-8"
        )
        fake_parser.processed_files.append(file_path)
        return [{"type": "text", "text": "parsed"}]

    fake_parser.parse_document = parse_document

    result = batch_parser.process_batch(
        [str(first_doc), str(second_doc)], str(tmp_path / "out")
    )

    assert sorted(result.successful_files) == sorted([str(first_doc), str(second_doc)])
    assert output_dirs[str(first_doc)] != output_dirs[str(second_doc)]
    assert (Path(output_dirs[str(first_doc)]) / "source.txt").read_text(
        encoding="utf-8"
    ) == "from source A"
    assert (Path(output_dirs[str(second_doc)]) / "source.txt").read_text(
        encoding="utf-8"
    ) == "from source B"


def test_timeout_is_applied_per_file_not_to_entire_batch(monkeypatch, tmp_path):
    batch_parser, fake_parser = _make_batch_parser(monkeypatch)
    docs_dir, first_doc, second_doc = _seed_two_docs(tmp_path)
    batch_parser.timeout_per_file = 0.1

    original_parse = fake_parser.parse_document

    def slow_parse(*args, **kwargs):
        time.sleep(0.06)
        return original_parse(*args, **kwargs)

    fake_parser.parse_document = slow_parse

    result = batch_parser.process_batch([str(docs_dir)], str(tmp_path / "out"))

    # Both files finish under the per-file timeout, so both succeed. The old
    # as_completed(timeout=...) applied the timeout to the whole batch and would
    # have failed here. Compare sorted since glob order is not defined.
    assert sorted(result.successful_files) == sorted([str(first_doc), str(second_doc)])
    assert result.failed_files == []


def test_timeout_is_measured_from_each_worker_start(monkeypatch, tmp_path):
    batch_parser, _ = _make_batch_parser(monkeypatch)
    _, first_doc, second_doc = _seed_two_docs(tmp_path)
    batch_parser.max_workers = 2
    batch_parser.timeout_per_file = 1.0
    second_started = threading.Event()

    def slow_process(file_path, output_dir, parse_method="auto", **kwargs):
        if file_path == str(first_doc):
            second_started.wait()
            time.sleep(0.8)
        else:
            second_started.set()
            time.sleep(1.2)
        return True, file_path, None

    monkeypatch.setattr(batch_parser, "process_single_file", slow_process)

    result = batch_parser.process_batch(
        [str(first_doc), str(second_doc)], str(tmp_path / "out")
    )

    assert result.successful_files == [str(first_doc)]
    assert result.failed_files == [str(second_doc)]
    assert "timed out" in result.errors[str(second_doc)]


def test_queued_file_is_not_charged_for_waiting_behind_slow_file(monkeypatch, tmp_path):
    batch_parser, _ = _make_batch_parser(monkeypatch)
    _, first_doc, second_doc = _seed_two_docs(tmp_path)
    batch_parser.max_workers = 1
    batch_parser.timeout_per_file = 0.3
    ran = []

    def slow_process(file_path, output_dir, parse_method="auto", **kwargs):
        ran.append(file_path)
        if file_path == str(first_doc):
            time.sleep(1.0)
        return True, file_path, None

    monkeypatch.setattr(batch_parser, "process_single_file", slow_process)

    result = batch_parser.process_batch(
        [str(first_doc), str(second_doc)], str(tmp_path / "out")
    )

    assert result.failed_files == [str(first_doc)]
    assert result.successful_files == [str(second_doc)]
    assert ran == [str(first_doc), str(second_doc)]


@pytest.mark.parametrize(
    "first_options,second_options",
    [
        ({"parse_method": "auto"}, {"parse_method": "ocr"}),
        ({"lang": "en"}, {"lang": "ch"}),
        ({"start_page": 0, "end_page": 1}, {"start_page": 2, "end_page": 3}),
        ({"include_layout_blocks": False}, {"include_layout_blocks": True}),
    ],
)
def test_incremental_reprocesses_when_parse_options_change(
    monkeypatch, tmp_path, first_options, second_options
):
    batch_parser, fake_parser = _make_batch_parser(monkeypatch)
    document = tmp_path / "document.txt"
    document.write_text("unchanged source", encoding="utf-8")
    output_dir = str(tmp_path / "out")
    inputs = [str(document)]

    batch_parser.process_batch(inputs, output_dir, incremental=True, **first_options)
    fake_parser.processed_files.clear()
    result = batch_parser.process_batch(
        inputs, output_dir, incremental=True, **second_options
    )

    assert result.successful_files == inputs
    assert result.skipped_files == []
    assert fake_parser.processed_files == inputs
    repeated = batch_parser.process_batch(
        inputs, output_dir, incremental=True, **second_options
    )
    assert repeated.skipped_files == inputs


def test_incremental_reprocesses_when_parser_changes(monkeypatch, tmp_path):
    batch_parser, fake_parser = _make_batch_parser(monkeypatch)
    document = tmp_path / "document.txt"
    document.write_text("unchanged source", encoding="utf-8")
    inputs = [str(document)]
    output_dir = str(tmp_path / "out")
    batch_parser.process_batch(inputs, output_dir, incremental=True)

    # A different parser instance shares the same output directory/manifest.
    other = type(batch_parser)(
        parser_type="other", show_progress=False, skip_installation_check=True
    )
    fake_parser.processed_files.clear()
    result = other.process_batch(inputs, output_dir, incremental=True)

    assert result.successful_files == inputs
    assert fake_parser.processed_files == inputs


def test_incremental_legacy_manifest_is_refreshed_once(monkeypatch, tmp_path):
    batch_parser, fake_parser = _make_batch_parser(monkeypatch)
    document = tmp_path / "document.txt"
    document.write_text("unchanged source", encoding="utf-8")
    inputs = [str(document)]
    output_dir = str(tmp_path / "out")
    signature = batch_parser._file_signature(str(document))
    batch_parser._save_incremental_manifest(output_dir, {signature["path"]: signature})

    result = batch_parser.process_batch(inputs, output_dir, incremental=True)
    assert result.successful_files == inputs
    assert fake_parser.processed_files == inputs
    assert (
        batch_parser.process_batch(inputs, output_dir, incremental=True).skipped_files
        == inputs
    )


def test_incremental_configuration_is_per_file_and_failed_reparse_is_retried(
    monkeypatch, tmp_path
):
    batch_parser, fake_parser = _make_batch_parser(monkeypatch)
    _docs_dir, first_doc, second_doc = _seed_two_docs(tmp_path)
    inputs = [str(first_doc), str(second_doc)]
    output_dir = str(tmp_path / "out")
    batch_parser.process_batch(inputs, output_dir, incremental=True, lang="en")
    original_parse = fake_parser.parse_document

    def fail_second(file_path, **kwargs):
        if file_path == str(second_doc):
            raise RuntimeError("temporary parser failure")
        return original_parse(file_path, **kwargs)

    fake_parser.parse_document = fail_second
    changed = batch_parser.process_batch(
        inputs, output_dir, incremental=True, lang="ch"
    )
    assert changed.successful_files == [str(first_doc)]
    assert changed.failed_files == [str(second_doc)]

    fake_parser.parse_document = original_parse
    retried = batch_parser.process_batch(
        inputs, output_dir, incremental=True, lang="ch"
    )
    assert retried.successful_files == [str(second_doc)]
    assert retried.skipped_files == [str(first_doc)]


def test_incremental_option_order_and_worker_count_do_not_invalidate(
    monkeypatch, tmp_path
):
    batch_parser, fake_parser = _make_batch_parser(monkeypatch)
    document = tmp_path / "document.txt"
    document.write_text("source", encoding="utf-8")
    inputs = [str(document)]
    output_dir = str(tmp_path / "out")
    batch_parser.process_batch(
        inputs, output_dir, incremental=True, lang="en", start_page=0
    )
    batch_parser.max_workers = 3
    result = batch_parser.process_batch(
        inputs, output_dir, incremental=True, start_page=0, lang="en"
    )
    assert result.skipped_files == inputs
    assert fake_parser.processed_files == inputs


def test_incremental_dry_run_with_new_options_preserves_manifest(monkeypatch, tmp_path):
    batch_parser, fake_parser = _make_batch_parser(monkeypatch)
    document = tmp_path / "document.txt"
    document.write_text("source", encoding="utf-8")
    inputs = [str(document)]
    output_dir = str(tmp_path / "out")
    batch_parser.process_batch(inputs, output_dir, incremental=True, lang="en")
    manifest_path = batch_parser._manifest_path(output_dir)
    before = manifest_path.read_bytes()
    result = batch_parser.process_batch(
        inputs, output_dir, incremental=True, dry_run=True, lang="ch"
    )
    assert result.successful_files == inputs
    assert result.skipped_files == []
    assert manifest_path.read_bytes() == before
    assert fake_parser.processed_files == inputs


def test_incremental_does_not_persist_raw_parser_options(monkeypatch, tmp_path):
    batch_parser, _ = _make_batch_parser(monkeypatch)
    document = tmp_path / "document.txt"
    document.write_text("source", encoding="utf-8")
    output_dir = str(tmp_path / "out")
    batch_parser.process_batch(
        [str(document)], output_dir, incremental=True, api_key="private-test-key"
    )
    manifest_text = batch_parser._manifest_path(output_dir).read_text(encoding="utf-8")
    assert "private-test-key" not in manifest_text
    assert json.loads(manifest_text)["files"]


def test_incremental_custom_option_objects_disable_reuse(monkeypatch, tmp_path):
    batch_parser, fake_parser = _make_batch_parser(monkeypatch)
    document = tmp_path / "document.txt"
    document.write_text("source", encoding="utf-8")
    inputs = [str(document)]
    output_dir = str(tmp_path / "out")
    custom_option = object()
    for _ in range(2):
        result = batch_parser.process_batch(
            inputs, output_dir, incremental=True, custom_option=custom_option
        )
        assert result.successful_files == inputs
        assert result.skipped_files == []
    assert fake_parser.processed_files == inputs * 2


def test_empty_parse_is_retried_on_next_incremental_run(monkeypatch, tmp_path):
    batch, parser = _make_batch_parser(monkeypatch)
    source = tmp_path / "input.txt"
    source.write_text("Recoverable content", encoding="utf-8")
    inputs = [str(source)]
    output = str(tmp_path / "out")

    with monkeypatch.context() as patch:
        patch.setattr(parser, "parse_document", lambda **kwargs: [])
        first = batch.process_batch(inputs, output, incremental=True)

    assert first.failed_files == inputs
    assert "No content was extracted" in first.errors[str(source)]
    retry = batch.process_batch(inputs, output, incremental=True)
    assert retry.successful_files == inputs
    assert parser.processed_files == inputs


def test_failed_reparse_invalidates_previous_configuration(monkeypatch, tmp_path):
    batch_parser, fake_parser = _make_batch_parser(monkeypatch)
    document = tmp_path / "document.txt"
    document.write_text("source", encoding="utf-8")
    inputs = [str(document)]
    output_dir = str(tmp_path / "out")
    batch_parser.process_batch(inputs, output_dir, incremental=True, lang="en")
    original_parse = fake_parser.parse_document

    def fail_parse(**kwargs):
        raise RuntimeError("parser failed after overwriting old output")

    fake_parser.parse_document = fail_parse
    result = batch_parser.process_batch(inputs, output_dir, incremental=True, lang="ch")
    assert result.failed_files == inputs
    fake_parser.parse_document = original_parse
    restored = batch_parser.process_batch(
        inputs, output_dir, incremental=True, lang="en"
    )
    assert restored.successful_files == inputs
    assert restored.skipped_files == []


@pytest.mark.parametrize(
    "first_options,second_options",
    [
        ({}, {"include_layout_blocks": False}),
        ({}, {"lang": None}),
        ({"lang": "en"}, {"lang": "en", "start_page": None}),
    ],
)
def test_incremental_explicit_defaults_do_not_invalidate(
    monkeypatch, tmp_path, first_options, second_options
):
    batch_parser, fake_parser = _make_batch_parser(monkeypatch)
    document = tmp_path / "document.txt"
    document.write_text("unchanged source", encoding="utf-8")
    output_dir = str(tmp_path / "out")
    inputs = [str(document)]

    batch_parser.process_batch(inputs, output_dir, incremental=True, **first_options)
    fake_parser.processed_files.clear()
    result = batch_parser.process_batch(
        inputs, output_dir, incremental=True, **second_options
    )

    assert result.skipped_files == inputs
    assert fake_parser.processed_files == []


def test_incremental_parser_name_case_does_not_invalidate(monkeypatch, tmp_path):
    batch_parser, fake_parser = _make_batch_parser(monkeypatch)
    document = tmp_path / "document.txt"
    document.write_text("unchanged source", encoding="utf-8")
    inputs = [str(document)]
    output_dir = str(tmp_path / "out")
    batch_parser.process_batch(inputs, output_dir, incremental=True)

    upper = type(batch_parser)(
        parser_type=batch_parser.parser_type.upper(),
        show_progress=False,
        skip_installation_check=True,
    )
    fake_parser.processed_files.clear()
    result = upper.process_batch(inputs, output_dir, incremental=True)

    assert result.skipped_files == inputs
    assert fake_parser.processed_files == []


@pytest.mark.parametrize(
    "original,changed",
    [
        ({1: "title"}, {"1": "title"}),
        ({"ranges": [(1, 3)]}, {"ranges": [[1, 3]]}),
    ],
)
def test_incremental_does_not_conflate_custom_option_types(
    monkeypatch, tmp_path, original, changed
):
    batch_parser, fake_parser = _make_batch_parser(monkeypatch)
    document = tmp_path / "document.txt"
    document.write_text("source", encoding="utf-8")
    inputs = [str(document)]
    output_dir = str(tmp_path / "out")

    def parse(pages):
        return batch_parser.process_batch(
            inputs, output_dir, incremental=True, pages=pages
        )

    assert parse(original).successful_files == inputs
    assert parse(changed).successful_files == inputs
    assert parse(changed).skipped_files == inputs
    assert parse(original).successful_files == inputs
    assert fake_parser.processed_files == inputs * 3


def test_incremental_refreshes_ambiguous_legacy_option_digest(monkeypatch, tmp_path):
    batch_parser, _ = _make_batch_parser(monkeypatch)
    document = tmp_path / "document.txt"
    document.write_text("source", encoding="utf-8")
    inputs = [str(document)]
    output_dir = str(tmp_path / "out")
    options = {"incremental": True, "pages": {"1": "title"}}
    batch_parser.process_batch(inputs, output_dir, **options)

    # Old manifests could have been written for an integer page key.
    legacy = {
        "parser": "fake",
        "parse_method": "auto",
        "kwargs": {"pages": {1: "title"}},
    }
    manifest = batch_parser._load_incremental_manifest(output_dir)
    manifest[str(document.resolve())]["parse_config"] = hashlib.sha256(
        json.dumps(legacy, sort_keys=True).encode()
    ).hexdigest()
    batch_parser._save_incremental_manifest(output_dir, manifest)

    refreshed = batch_parser.process_batch(inputs, output_dir, **options)
    assert refreshed.successful_files == inputs
    assert (
        batch_parser.process_batch(inputs, output_dir, **options).skipped_files
        == inputs
    )


def test_incremental_custom_parser_option_change_still_invalidates(
    monkeypatch, tmp_path
):
    # Options outside the built-in set are kept verbatim: a custom parser may
    # depend on them, so changing one must still force a reparse.
    batch_parser, fake_parser = _make_batch_parser(monkeypatch)
    document = tmp_path / "document.txt"
    document.write_text("unchanged source", encoding="utf-8")
    inputs = [str(document)]
    output_dir = str(tmp_path / "out")

    batch_parser.process_batch(inputs, output_dir, incremental=True, custom_mode="a")
    fake_parser.processed_files.clear()
    result = batch_parser.process_batch(
        inputs, output_dir, incremental=True, custom_mode="b"
    )

    assert result.successful_files == inputs
    assert fake_parser.processed_files == inputs


@pytest.mark.parametrize("fail_reparse", [False, True])
def test_non_incremental_reparse_invalidates_old_artifacts(
    monkeypatch, tmp_path, fail_reparse
):
    batch_parser, fake_parser = _make_batch_parser(monkeypatch)
    _, first_doc, second_doc = _seed_two_docs(tmp_path)
    inputs = [str(first_doc), str(second_doc)]
    output_dir = str(tmp_path / "out")

    def parse_with_artifacts(file_path, output_dir, method="auto", **kwargs):
        artifact = Path(output_dir) / "result.txt"
        artifact.write_text(kwargs["lang"], encoding="utf-8")
        if fail_reparse and kwargs["lang"] == "ch":
            raise RuntimeError("failed after replacing the artifact")
        return [{"type": "text", "text": kwargs["lang"]}]

    fake_parser.parse_document = parse_with_artifacts
    batch_parser.process_batch(inputs, output_dir, incremental=True, lang="en")
    result = batch_parser.process_batch(
        [str(first_doc)], output_dir, incremental=False, lang="ch"
    )
    assert result.failed_files == ([str(first_doc)] if fail_reparse else [])
    artifact = batch_parser._file_output_dir(output_dir, str(first_doc)) / "result.txt"
    assert artifact.read_text(encoding="utf-8") == "ch"

    restored = batch_parser.process_batch(
        inputs, output_dir, incremental=True, lang="en"
    )
    assert restored.successful_files == [str(first_doc)]
    assert restored.skipped_files == [str(second_doc)]
    assert artifact.read_text(encoding="utf-8") == "en"


@pytest.mark.parametrize("missing_output", [False, True])
def test_interrupted_incremental_reparse_does_not_reuse_partial_output(
    monkeypatch, tmp_path, missing_output
):
    batch, parser = _make_batch_parser(monkeypatch)
    _, first, second = _seed_two_docs(tmp_path)
    inputs = [str(first), str(second)]
    output = str(tmp_path / "out")

    def parse(file_path, output_dir, lang, **kwargs):
        (Path(output_dir) / "result.txt").write_text(lang, encoding="utf-8")
        if lang == "ch":
            raise asyncio.CancelledError()
        return [{"type": "text", "text": lang}]

    parser.parse_document = parse
    batch.process_batch(inputs, output, incremental=True, lang="en")
    folder = batch._file_output_dir(output, str(first))
    if missing_output:
        shutil.rmtree(folder)
    with pytest.raises(asyncio.CancelledError):
        batch.process_batch(inputs[:1], output, incremental=True, lang="ch")
    assert (folder / "result.txt").read_text(encoding="utf-8") == "ch"

    retry = batch.process_batch(inputs, output, incremental=True, lang="en")
    assert retry.successful_files == [str(first)]
    assert retry.skipped_files == [str(second)]
    assert (folder / "result.txt").read_text(encoding="utf-8") == "en"


def test_non_incremental_dry_run_preserves_manifest(monkeypatch, tmp_path):
    batch_parser, _ = _make_batch_parser(monkeypatch)
    _, first_doc, _ = _seed_two_docs(tmp_path)
    inputs = [str(first_doc)]
    output_dir = str(tmp_path / "out")
    batch_parser.process_batch(inputs, output_dir, incremental=True, lang="en")
    manifest = batch_parser._manifest_path(output_dir)
    before = manifest.read_bytes()
    batch_parser.process_batch(
        inputs, output_dir, incremental=False, dry_run=True, lang="ch"
    )
    assert manifest.read_bytes() == before
    result = batch_parser.process_batch(inputs, output_dir, incremental=True, lang="en")
    assert result.skipped_files == inputs


def test_non_incremental_run_does_not_create_manifest(monkeypatch, tmp_path):
    batch_parser, _ = _make_batch_parser(monkeypatch)
    _, first_doc, _ = _seed_two_docs(tmp_path)
    output_dir = str(tmp_path / "out")
    result = batch_parser.process_batch([str(first_doc)], output_dir)
    assert result.successful_files == [str(first_doc)]
    assert not batch_parser._manifest_path(output_dir).exists()


@pytest.mark.parametrize("incremental", [False, True])
def test_reparse_waits_for_manifest_invalidation(monkeypatch, tmp_path, incremental):
    batch_parser, fake_parser = _make_batch_parser(monkeypatch)
    _, first_doc, _ = _seed_two_docs(tmp_path)
    inputs = [str(first_doc)]
    output_dir = str(tmp_path / "out")
    batch_parser.process_batch(inputs, output_dir, incremental=True)
    fake_parser.processed_files.clear()

    def fail_save(*args):
        raise OSError("manifest cannot be replaced")

    monkeypatch.setattr(batch_parser, "_save_incremental_manifest", fail_save)
    with pytest.raises(OSError, match="manifest cannot be replaced"):
        batch_parser.process_batch(
            inputs, output_dir, incremental=incremental, lang="ch"
        )
    assert fake_parser.processed_files == []


@pytest.mark.parametrize("dry_run", [None, False, True])
def test_rag_batch_dry_run_skips_ingestion(monkeypatch, tmp_path, dry_run):
    _load_batch_parser_module(monkeypatch)
    repo_root = Path(__file__).parents[1]
    spec = importlib.util.spec_from_file_location(
        "raganything.batch", repo_root / "raganything" / "batch.py"
    )
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "raganything.batch", module)
    spec.loader.exec_module(module)
    events = []

    class Harness(module.BatchMixin):
        config = types.SimpleNamespace(
            parser="fake",
            parser_output_dir=str(tmp_path / "out"),
            parse_method="auto",
            max_concurrent_files=1,
            recursive_folder_processing=False,
        )
        logger = types.SimpleNamespace(info=lambda *args: None)
        callback_manager = types.SimpleNamespace(
            dispatch=lambda name, **data: events.append((name, data))
        )

        def __init__(self):
            self.initialized = False
            self.processed = []

        async def _ensure_lightrag_initialized(self):
            self.initialized = True
            return {"success": True}

        async def process_document_complete(self, file_path, **kwargs):
            assert "dry_run" not in kwargs
            self.processed.append(file_path)

    document = tmp_path / "document.txt"
    document.write_text("test document", encoding="utf-8")
    harness = Harness()
    options = {} if dry_run is None else {"dry_run": dry_run}
    dry_run = bool(dry_run)
    result = asyncio.run(
        harness.process_documents_with_rag_batch(
            [str(document)], show_progress=False, **options
        )
    )

    assert result["parse_result"].dry_run is dry_run
    assert result["parse_result"].successful_files == [str(document)]
    assert harness.initialized is (not dry_run)
    assert harness.processed == ([] if dry_run else [str(document)])
    assert result["successful_rag_files"] == (0 if dry_run else 1)
    assert result["failed_rag_files"] == 0
    assert result["skipped_rag_files"] == 0
    assert result["rag_results"] == (
        {} if dry_run else {str(document): {"status": "success", "processed": True}}
    )
    assert [name for name, _ in events] == ["on_batch_start", "on_batch_complete"]
    assert events[-1][1]["successful"] == (0 if dry_run else 1)
    assert events[-1][1]["failed"] == 0
