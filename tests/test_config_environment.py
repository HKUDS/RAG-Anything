"""Environment defaults are captured when a configuration is constructed."""

import pytest
from dotenv import load_dotenv

from raganything.config import RAGAnythingConfig


def test_environment_loaded_after_import(tmp_path, monkeypatch):
    monkeypatch.delenv("MINERU_PARSE_METHOD", raising=False)
    values = {
        "WORKING_DIR": "./loaded-storage",
        "PARSER": "docling",
        "MAX_CONCURRENT_FILES": "4",
        "ENABLE_IMAGE_PROCESSING": "false",
    }
    for key in values:
        monkeypatch.setenv(key, "")
    env_file = tmp_path / ".env"
    env_file.write_text("\n".join(f"{key}={value}" for key, value in values.items()))
    load_dotenv(env_file, override=True)

    config = RAGAnythingConfig()
    assert config.working_dir == "./loaded-storage"
    assert config.parser == "docling"
    assert config.max_concurrent_files == 4
    assert config.enable_image_processing is False


def test_each_configuration_captures_current_environment(monkeypatch):
    monkeypatch.setenv("MAX_CONCURRENT_FILES", "2")
    first = RAGAnythingConfig()
    monkeypatch.setenv("MAX_CONCURRENT_FILES", "3")
    second = RAGAnythingConfig()
    explicit = RAGAnythingConfig(max_concurrent_files=7)
    assert first.max_concurrent_files == 2
    assert second.max_concurrent_files == 3
    assert explicit.max_concurrent_files == 7


@pytest.mark.parametrize("parse_method", ["auto", "txt"])
def test_explicit_parse_method_overrides_legacy_environment(monkeypatch, parse_method):
    monkeypatch.delenv("PARSE_METHOD", raising=False)
    monkeypatch.setenv("MINERU_PARSE_METHOD", "ocr")

    assert RAGAnythingConfig(parse_method=parse_method).parse_method == parse_method


@pytest.mark.parametrize("parse_method", [None, ""])
def test_legacy_parse_method_is_an_environment_fallback(monkeypatch, parse_method):
    if parse_method is None:
        monkeypatch.delenv("PARSE_METHOD", raising=False)
    else:
        monkeypatch.setenv("PARSE_METHOD", parse_method)
    monkeypatch.setenv("MINERU_PARSE_METHOD", "ocr")

    with pytest.warns(DeprecationWarning, match="MINERU_PARSE_METHOD is deprecated"):
        assert RAGAnythingConfig().parse_method == "ocr"


def test_current_parse_method_environment_overrides_legacy(monkeypatch):
    monkeypatch.setenv("PARSE_METHOD", "txt")
    monkeypatch.setenv("MINERU_PARSE_METHOD", "ocr")

    assert RAGAnythingConfig().parse_method == "txt"


def test_parse_method_defaults_to_auto_without_environment(monkeypatch):
    monkeypatch.delenv("PARSE_METHOD", raising=False)
    monkeypatch.delenv("MINERU_PARSE_METHOD", raising=False)

    assert RAGAnythingConfig().parse_method == "auto"


def test_subclass_post_init_receives_explicit_parse_method(monkeypatch):
    monkeypatch.delenv("PARSE_METHOD", raising=False)
    monkeypatch.setenv("MINERU_PARSE_METHOD", "ocr")

    class CustomConfig(RAGAnythingConfig):
        def __post_init__(self):
            super().__post_init__()
            self.initial_parse_method = self.parse_method

    assert CustomConfig(parse_method="txt").initial_parse_method == "txt"
