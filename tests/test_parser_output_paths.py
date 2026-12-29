"""Single and batch parsers must agree on a usable output directory."""

import hashlib
import os
from pathlib import Path

import pytest

from raganything.batch_parser import BatchParser
from raganything.parser import Parser


@pytest.mark.parametrize(
    "prefix",
    ["x" * 249, "x" + ("📄" * 124 if os.name == "nt" else "图" * 83)],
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
