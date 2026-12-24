import pytest

from raganything.base import DocStatus
from raganything.processor import ProcessorMixin


class FakeLogger:
    def info(self, *args, **kwargs):
        pass

    def warning(self, *args, **kwargs):
        pass

    def error(self, *args, **kwargs):
        pass

    def debug(self, *args, **kwargs):
        pass


class FakeDocStatusStorage:
    def __init__(self):
        self.records = {}
        self.index_done_calls = 0

    async def get_by_id(self, key):
        return self.records.get(key)

    async def upsert(self, data):
        self.records.update(data)

    async def index_done_callback(self):
        self.index_done_calls += 1


@pytest.mark.asyncio
async def test_lightrag_api_init_failure_persists_failed_doc_status():
    class DummyProcessor(ProcessorMixin):
        pass

    processor = DummyProcessor()
    processor.logger = FakeLogger()
    processor.config = type(
        "Config",
        (),
        {
            "use_full_path": False,
            "parser": "mineru",
        },
    )()
    processor.lightrag = type(
        "FakeLightRAG",
        (),
        {"doc_status": FakeDocStatusStorage()},
    )()

    async def fake_ensure_lightrag_initialized():
        return {"success": False, "error": "missing llm_model_func"}

    processor._ensure_lightrag_initialized = fake_ensure_lightrag_initialized

    result = await processor.process_document_complete_lightrag_api("sample.pdf")

    assert result is False
    doc_status = processor.lightrag.doc_status.records["doc-pre-sample.pdf"]
    assert doc_status["status"] == DocStatus.FAILED
    assert doc_status["error_msg"] == "missing llm_model_func"
    assert doc_status["file_path"] == "sample.pdf"
    assert processor.lightrag.doc_status.index_done_calls == 1


# The `parser` argument used to only rename config.parser: the parser instance
# built for the old config kept doing the parsing and the result was then
# cached under the new parser name.
@pytest.mark.asyncio
async def test_lightrag_api_parser_argument_selects_the_parser(monkeypatch, tmp_path):
    import asyncio

    import raganything.processor as processor_module

    parsed_with = {}

    class RecordingParser:
        def __init__(self, name):
            self.name = name

        def check_installation(self):
            return True

        def parse_pdf(self, pdf_path, **kwargs):
            parsed_with[pdf_path.name] = self.name
            raise RuntimeError("stop after parsing")

    monkeypatch.setattr(
        processor_module, "get_parser", lambda name: RecordingParser(name)
    )

    class DummyProcessor(ProcessorMixin):
        pass

    processor = DummyProcessor()
    processor.logger = FakeLogger()
    processor.config = type(
        "Config",
        (),
        {
            "use_full_path": False,
            "parser": "mineru",
            "parser_output_dir": str(tmp_path / "output"),
            "parse_method": "auto",
            "display_content_stats": False,
        },
    )()
    processor.doc_parser = RecordingParser("mineru")
    processor.parse_cache = None
    processor.lightrag = type(
        "FakeLightRAG", (), {"doc_status": FakeDocStatusStorage()}
    )()

    async def fake_ensure_lightrag_initialized(*, require_parser=True):
        return {"success": True}

    async def fake_pipeline_status_and_lock():
        await asyncio.sleep(0)  # Let the other call start before either parses.
        return {"history_messages": []}, asyncio.Lock()

    processor._ensure_lightrag_initialized = fake_ensure_lightrag_initialized
    processor._lightrag_pipeline_status_and_lock = fake_pipeline_status_and_lock

    paths = [tmp_path / name for name in ("a.pdf", "b.pdf", "default.pdf")]
    for path in paths:
        path.write_bytes(b"%PDF-1.4\n")

    assert await asyncio.gather(
        processor.process_document_complete_lightrag_api(
            str(paths[0]), parser="docling"
        ),
        processor.process_document_complete_lightrag_api(
            str(paths[1]), parser="paddleocr"
        ),
    ) == [False, False]
    assert (
        await processor.process_document_complete_lightrag_api(str(paths[2])) is False
    )
    assert parsed_with == {
        "a.pdf": "docling",
        "b.pdf": "paddleocr",
        "default.pdf": "mineru",
    }
    assert processor.config.parser == processor.doc_parser.name == "mineru"
