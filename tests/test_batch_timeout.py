"""A stuck MinerU parse must end at ``timeout_per_file``, not hold up the batch.

Most tests run a fake ``mineru`` on PATH through the real subprocess code. Like
MinerU 3.x, it works in a server child with its own session, which it stops
before it exits.
"""

import os
import signal
import sys
from unittest.mock import MagicMock

import pytest

import raganything.parser as parser_module
from raganything.batch_parser import BatchParser
from raganything.parser import MineruParser

FAKE_MINERU = f"""#!{sys.executable}
import json, subprocess, sys, time
from pathlib import Path

options = dict(zip(sys.argv[1::2], sys.argv[2::2]))
source, output = Path(options["-p"]), Path(options["-o"])
server = subprocess.Popen(
    [sys.executable, "-c", "import time; time.sleep(15)"], start_new_session=True
)
source.with_suffix(".server").write_text(str(server.pid))
try:
    if source.stem == "stuck":
        time.sleep(15)
    output.mkdir(parents=True, exist_ok=True)
    blocks = [{{"type": "text", "text": source.stem, "page_idx": 0}}]
    (output / f"{{source.stem}}_content_list.json").write_text(json.dumps(blocks))
finally:
    server.kill()
    server.wait()
"""

posix_only = pytest.mark.skipif(
    os.name == "nt", reason="the fake mineru executable is a POSIX script"
)


def _fake_mineru(monkeypatch, tmp_path, script):
    command = tmp_path / "bin" / "mineru"
    command.parent.mkdir()
    command.write_text(script, encoding="utf-8")
    command.chmod(0o755)
    monkeypatch.setenv("PATH", str(command.parent), prepend=os.pathsep)


def _pdf(tmp_path, name):
    path = tmp_path / f"{name}.pdf"
    path.write_bytes(b"%PDF-1.4\n%%EOF")
    return str(path)


def _batch_parser(**options):
    return BatchParser(show_progress=False, skip_installation_check=True, **options)


@posix_only
def test_stuck_mineru_file_is_stopped_at_the_limit(monkeypatch, tmp_path):
    _fake_mineru(monkeypatch, tmp_path, FAKE_MINERU)
    stuck, fine = _pdf(tmp_path, "stuck"), _pdf(tmp_path, "fine")

    result = _batch_parser(max_workers=1, timeout_per_file=2).process_batch(
        [stuck, fine], str(tmp_path / "out")
    )

    assert result.errors == {stuck: "Processing timed out after 2 seconds"}
    assert result.successful_files == [fine]
    assert not list((tmp_path / "out").rglob("stuck_content_list.json"))
    server_pid = int((tmp_path / "stuck.server").read_text())
    with pytest.raises(ProcessLookupError):
        os.kill(server_pid, 0)


@posix_only
def test_mineru_that_ignores_the_interrupt_is_killed(monkeypatch, tmp_path):
    finished = tmp_path / "finished"
    _fake_mineru(
        monkeypatch, tmp_path, f"#!/bin/sh\ntrap '' INT\nsleep 5\ntouch '{finished}'\n"
    )
    monkeypatch.setattr(parser_module, "_MINERU_STOP_SECONDS", 0.2)

    with pytest.raises(RuntimeError, match="did not finish within 0.5s"):
        MineruParser().parse_pdf(_pdf(tmp_path, "stuck"), tmp_path / "out", timeout=0.5)
    assert not finished.exists()


@posix_only
def test_mineru_is_killed_at_once_if_it_inherits_an_ignored_interrupt(
    monkeypatch, tmp_path
):
    finished = tmp_path / "finished"
    _fake_mineru(monkeypatch, tmp_path, f"#!/bin/sh\nsleep 5\ntouch '{finished}'\n")
    previous = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        with pytest.raises(RuntimeError, match="did not finish within 0.5s"):
            MineruParser().parse_pdf(
                _pdf(tmp_path, "stuck"), tmp_path / "out", timeout=0.5
            )
    finally:
        signal.signal(signal.SIGINT, previous)
    assert not finished.exists()


def test_windows_stops_the_whole_mineru_process_tree(monkeypatch):
    monkeypatch.setattr(parser_module, "_IS_WINDOWS", True)
    monkeypatch.setattr(parser_module.subprocess, "CREATE_NO_WINDOW", 0, raising=False)
    run = MagicMock()
    monkeypatch.setattr(parser_module.subprocess, "run", run)

    MineruParser._stop_mineru_process(MagicMock(pid=42))

    assert run.call_args.args == (["taskkill", "/PID", "42", "/T", "/F"],)


@pytest.mark.parametrize(
    "parser_type,options,received",
    [
        ("mineru", {}, {"timeout": 300}),
        ("MinerU", {}, {"timeout": 300}),
        ("mineru", {"timeout": 5}, {"timeout": 5}),
        ("mineru", {"timeout": None}, {"timeout": None}),
        ("docling", {}, {}),
    ],
)
def test_limit_reaches_only_mineru_and_an_explicit_timeout_wins(
    monkeypatch, tmp_path, parser_type, options, received
):
    batch_parser = _batch_parser(parser_type=parser_type)
    parse = MagicMock(return_value=[{"type": "text", "text": "x"}])
    monkeypatch.setattr(batch_parser.parser, "parse_document", parse)

    batch_parser.process_batch([_pdf(tmp_path, "a")], str(tmp_path / "out"), **options)

    passed = parse.call_args.kwargs
    assert {key: passed[key] for key in passed if key == "timeout"} == received


def test_changing_the_limit_does_not_reparse_unchanged_files(monkeypatch, tmp_path):
    blocks = [{"type": "text", "text": "x"}]
    monkeypatch.setattr(MineruParser, "parse_document", MagicMock(return_value=blocks))
    batch = ([_pdf(tmp_path, "a")], str(tmp_path / "out"))

    _batch_parser(timeout_per_file=300).process_batch(*batch, incremental=True)
    result = _batch_parser(timeout_per_file=600).process_batch(*batch, incremental=True)

    assert result.skipped_files == batch[0]
