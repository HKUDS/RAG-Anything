"""Same-name text files must not overwrite each other's converted PDF (#51)."""

import pytest

from test_parser_url_download import Parser


pytest.importorskip("reportlab")


def test_same_name_text_files_get_distinct_pdfs_in_shared_output_dir(tmp_path):
    first_dir = tmp_path / "a"
    second_dir = tmp_path / "b"
    first_dir.mkdir()
    second_dir.mkdir()
    first = first_dir / "notes.md"
    second = second_dir / "notes.md"
    first.write_text("# First\n\nfirst payload\n", encoding="utf-8")
    second.write_text("# Second\n\nsecond payload\n", encoding="utf-8")

    shared_out = tmp_path / "out"
    first_pdf = Parser.convert_text_to_pdf(first, output_dir=str(shared_out))
    second_pdf = Parser.convert_text_to_pdf(second, output_dir=str(shared_out))

    assert first_pdf != second_pdf
    assert first_pdf.exists()
    assert second_pdf.exists()
    assert first_pdf.read_bytes() != second_pdf.read_bytes()
