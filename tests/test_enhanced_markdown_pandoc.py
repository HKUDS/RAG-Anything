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
