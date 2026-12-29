"""Single and batch parsers must agree on a usable output directory."""

import hashlib
import os
import sys
from pathlib import Path

import pytest

from raganything.batch_parser import BatchParser
from raganything.parser import Parser


@pytest.mark.parametrize(
    "prefix",
    [
        "x" * 249,
        "x"
        + ("📄" * 124 if os.name == "nt" or sys.platform == "darwin" else "图" * 83),
    ],
)
def test_output_directories_fit_long_source_names(tmp_path, prefix):
    if os.name == "nt":
        # Exercise the component limit independently of the full path limit.
        tmp_path = Path("\\\\?\\" + str(tmp_path))
    directories = []
    for suffix in ("a", "b"):
        source = tmp_path / f"{prefix}{suffix}.pdf"
        source.touch()
        output = Parser._unique_output_dir(tmp_path, source)
        assert output == BatchParser._file_output_dir(str(tmp_path), str(source))
        assert prefix.startswith(output.name.rsplit("_", 1)[0])
        output.mkdir()
        directories.append(output)
    assert directories[0] != directories[1]


def test_existing_output_directory_name_is_unchanged(tmp_path):
    source = (tmp_path / "report.pdf").resolve()
    digest = hashlib.md5(str(source).encode()).hexdigest()[:8]
    assert Parser._unique_output_dir(tmp_path, source) == tmp_path / f"report_{digest}"


@pytest.mark.skipif(
    sys.platform != "darwin", reason="macOS output directory compatibility"
)
def test_keep_existing_macos_multibyte_directory(tmp_path, monkeypatch):
    source = (tmp_path / ("图" * 83 + ".txt")).resolve()
    source.write_text("Revenue: 42", encoding="utf-8")
    output = tmp_path / "out"
    digest = hashlib.md5(str(source).encode()).hexdigest()[:8]
    existing = output / f"{source.stem}_{digest}"
    parser = BatchParser(
        max_workers=1, show_progress=False, skip_installation_check=True
    )

    # Create a manifest using the pre-truncation directory layout.
    with monkeypatch.context() as old:
        old.setattr(parser, "_file_output_dir", lambda base, path: existing)
        first = parser.process_batch([str(source)], str(output), incremental=True)
        assert first.successful_files == [str(source)]

    assert Parser._unique_output_dir(output, source) == existing
    retry = parser.process_batch([str(source)], str(output), incremental=True)
    assert retry.skipped_files == [str(source)]
    assert [p for p in output.iterdir() if p.is_dir()] == [existing]
