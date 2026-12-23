from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import Mock

import pytest

from raganything import enhanced_markdown


@pytest.mark.parametrize("include_toc", [True, False])
def test_pandoc_honors_include_toc(include_toc, monkeypatch, tmp_path):
    monkeypatch.setattr(
        enhanced_markdown.EnhancedMarkdownConverter,
        "_check_backends",
        lambda self: {"pandoc_system": True},
    )
    run = Mock(return_value=CompletedProcess([], 0))
    monkeypatch.setattr(enhanced_markdown.subprocess, "run", run)

    converter = enhanced_markdown.EnhancedMarkdownConverter(
        enhanced_markdown.MarkdownConfig(include_toc=include_toc)
    )
    assert converter.convert_markdown_to_pdf(
        "# Example", str(tmp_path / "out.pdf"), method="pandoc_system"
    )

    run.assert_called_once()
    command = run.call_args.args[0]
    assert ("--toc" in command) == include_toc
    assert "--number-sections" in command


@pytest.mark.parametrize("text", ["# 多模态文档", "# Price 5 €"])
def test_pandoc_input_is_utf8_with_other_default_encoding(text, monkeypatch, tmp_path):
    monkeypatch.setattr(
        enhanced_markdown.EnhancedMarkdownConverter,
        "_check_backends",
        lambda self: {"pandoc_system": True},
    )
    named_temporary_file = enhanced_markdown.tempfile.NamedTemporaryFile

    def windows_temporary_file(*args, **kwargs):
        # Western Windows opens text files as cp1252 unless told otherwise.
        kwargs.setdefault("encoding", "cp1252")
        return named_temporary_file(*args, **kwargs)

    monkeypatch.setattr(
        enhanced_markdown.tempfile, "NamedTemporaryFile", windows_temporary_file
    )
    written = []

    def run(command, **kwargs):
        written.append(Path(command[1]).read_bytes())
        return CompletedProcess(command, 0)

    monkeypatch.setattr(enhanced_markdown.subprocess, "run", run)

    converter = enhanced_markdown.EnhancedMarkdownConverter()
    assert converter.convert_markdown_to_pdf(
        text, str(tmp_path / "out.pdf"), method="pandoc_system"
    )
    assert written == [text.encode("utf-8")]
