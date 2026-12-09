"""Tests for Remote MinerU and VLM HTTP backend configuration (#133).

Ensures that:
- MINERU_BACKEND, MINERU_VLM_URL, and MINERU_SOURCE environment variables populate RAGAnythingConfig
- Explicit RAGAnythingConfig parameters set mineru_backend, mineru_vlm_url, and mineru_source
- parse_document propagates config defaults to doc_parser.parse_pdf when kwargs are omitted
- Explicit kwargs passed to parse_document override config values
- _run_mineru_command correctly constructs -b, -u, and --source CLI flags for remote execution
"""

import logging
from unittest.mock import MagicMock, patch

import pytest

from raganything import RAGAnything
from raganything.config import RAGAnythingConfig
from raganything.parser import MineruParser
from raganything.processor import ProcessorMixin


class DummyProcessor(ProcessorMixin):
    def __init__(self, config=None):
        self.config = config or RAGAnythingConfig()
        self.doc_parser = MagicMock()
        self.logger = MagicMock()
        self.parse_cache = None


def test_mineru_remote_config_env_defaults(monkeypatch):
    """MINERU_* environment variables must populate RAGAnythingConfig defaults."""
    monkeypatch.setenv("MINERU_BACKEND", "vlm-http-client")
    monkeypatch.setenv("MINERU_VLM_URL", "http://remote-gpu:8000")
    monkeypatch.setenv("MINERU_SOURCE", "modelscope")

    config = RAGAnythingConfig()
    assert config.mineru_backend == "vlm-http-client"
    assert config.mineru_vlm_url == "http://remote-gpu:8000"
    assert config.mineru_source == "modelscope"


def test_mineru_remote_config_explicit_parameters():
    """Explicit parameters in RAGAnythingConfig must be stored."""
    config = RAGAnythingConfig(
        mineru_backend="vlm-http-client",
        mineru_vlm_url="http://remote-gpu:8000",
        mineru_source="huggingface",
    )
    assert config.mineru_backend == "vlm-http-client"
    assert config.mineru_vlm_url == "http://remote-gpu:8000"
    assert config.mineru_source == "huggingface"


@pytest.mark.asyncio
async def test_parse_document_propagates_remote_mineru_config(tmp_path):
    """parse_document must forward mineru_backend, mineru_vlm_url, mineru_source from config."""
    dummy_pdf = tmp_path / "test.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4 test")

    config = RAGAnythingConfig(
        working_dir=str(tmp_path),
        parser="mineru",
        mineru_backend="vlm-http-client",
        mineru_vlm_url="http://remote-gpu:8000",
        mineru_source="custom-source",
    )
    processor = DummyProcessor(config)
    processor.doc_parser.parse_pdf = MagicMock(
        return_value=[{"type": "text", "text": "sample"}]
    )

    content_list, _ = await processor.parse_document(str(dummy_pdf))
    assert len(content_list) == 1

    call_kwargs = processor.doc_parser.parse_pdf.call_args[1]
    assert call_kwargs["backend"] == "vlm-http-client"
    assert call_kwargs["vlm_url"] == "http://remote-gpu:8000"
    assert call_kwargs["source"] == "custom-source"


@pytest.mark.asyncio
async def test_parse_document_explicit_kwargs_override_config(tmp_path):
    """Explicit kwargs in parse_document must override RAGAnythingConfig defaults."""
    dummy_pdf = tmp_path / "test.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4 test")

    config = RAGAnythingConfig(
        working_dir=str(tmp_path),
        parser="mineru",
        mineru_backend="vlm-http-client",
        mineru_vlm_url="http://remote-gpu:8000",
    )
    processor = DummyProcessor(config)
    processor.doc_parser.parse_pdf = MagicMock(
        return_value=[{"type": "text", "text": "sample"}]
    )

    await processor.parse_document(
        str(dummy_pdf),
        backend="pipeline",
        vlm_url="http://local-override:9000",
    )

    call_kwargs = processor.doc_parser.parse_pdf.call_args[1]
    assert call_kwargs["backend"] == "pipeline"
    assert call_kwargs["vlm_url"] == "http://local-override:9000"


@pytest.fixture
def mineru_batch(tmp_path, monkeypatch):
    pdf = tmp_path / "document.pdf"
    pdf.write_bytes(b"%PDF-1.4 test")
    config = RAGAnythingConfig(
        working_dir=str(tmp_path / "storage"),
        parser_output_dir=str(tmp_path / "output"),
        parser="mineru",
        mineru_backend="vlm-http-client",
        mineru_vlm_url="http://remote-gpu.invalid:8000",
        mineru_source="modelscope",
    )
    parse = MagicMock(return_value=[{"type": "text", "text": "sample"}])
    monkeypatch.setattr(MineruParser, "parse_document", parse)
    return str(pdf), config, parse


@pytest.mark.asyncio
@pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize(
    ("parser_name", "options", "expected_backend", "expected_source"),
    [
        ("mineru", {}, "vlm-http-client", "modelscope"),
        (" MinerU ", {}, "vlm-http-client", "modelscope"),
        ("mineru", {"backend": "pipeline", "source": None}, "pipeline", None),
    ],
    ids=["defaults", "normalized-name", "overrides"],
)
async def test_batch_propagates_remote_mineru_config(
    mineru_batch, asynchronous, parser_name, options, expected_backend, expected_source
):
    pdf, config, parse = mineru_batch
    config.parser = parser_name
    rag = RAGAnything(config=config)

    if asynchronous:
        result = await rag.process_documents_batch_async(
            [pdf], show_progress=False, **options
        )
    else:
        result = rag.process_documents_batch([pdf], show_progress=False, **options)

    assert result.successful_files == [pdf]
    parse.assert_called_once()
    assert parse.call_args.kwargs["backend"] == expected_backend
    assert parse.call_args.kwargs["vlm_url"] == "http://remote-gpu.invalid:8000"
    assert parse.call_args.kwargs["source"] == expected_source


def test_batch_reparses_when_configured_mineru_url_changes(mineru_batch):
    pdf, config, parse = mineru_batch
    config.parser = " MinerU "
    rag = RAGAnything(config=config)
    options = {"show_progress": False, "incremental": True}

    assert rag.process_documents_batch([pdf], **options).successful_files == [pdf]
    assert rag.process_documents_batch([pdf], **options).skipped_files == [pdf]
    config.mineru_vlm_url = "http://remote-gpu.invalid:9000"
    assert rag.process_documents_batch([pdf], **options).successful_files == [pdf]
    assert [call.kwargs["vlm_url"] for call in parse.call_args_list] == [
        "http://remote-gpu.invalid:8000",
        "http://remote-gpu.invalid:9000",
    ]


def test_run_mineru_command_flags_for_remote_vlm(tmp_path, caplog):
    """_run_mineru_command must append -b, -u, and --source to the command line."""
    fake_input = tmp_path / "doc.pdf"
    fake_output = tmp_path / "out"
    vlm_url = "http://test-user:fake-secret@remote-gpu.invalid:8000"

    captured_cmds = []

    def fake_popen(cmd, **kwargs):
        captured_cmds.append(cmd)
        mock_proc = MagicMock()
        mock_proc.poll = MagicMock(return_value=0)
        mock_proc.wait = MagicMock(return_value=0)
        mock_proc.stdout = MagicMock()
        mock_proc.stdout.readline = MagicMock(side_effect=[f"Server: {vlm_url}\n", ""])
        mock_proc.stderr = MagicMock()
        mock_proc.stderr.readline = MagicMock(return_value="")
        return mock_proc

    with (
        patch("subprocess.Popen", side_effect=fake_popen),
        caplog.at_level(logging.INFO, logger=MineruParser.logger.name),
    ):
        MineruParser._run_mineru_command(
            input_path=fake_input,
            output_dir=fake_output,
            method="auto",
            backend="vlm-http-client",
            vlm_url=vlm_url,
            source="huggingface",
        )

    assert len(captured_cmds) == 1
    cmd = captured_cmds[0]
    assert "-b" in cmd
    assert cmd[cmd.index("-b") + 1] == "vlm-http-client"
    assert "-u" in cmd
    assert cmd[cmd.index("-u") + 1] == vlm_url
    assert "--source" in cmd
    assert cmd[cmd.index("--source") + 1] == "huggingface"
    assert "Executing mineru command:" in caplog.text
    assert "Server: " in caplog.text
    assert "fake-secret" not in caplog.text
