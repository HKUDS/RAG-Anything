"""Offline tests for the reproduction script's binary judge scores."""

import asyncio
import json
import logging
import runpy
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest


@pytest.fixture
def evaluator(monkeypatch, tmp_path):
    script = (
        Path(__file__).resolve().parents[1] / "reproduce" / "llm_answer_evaluator.py"
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "path", sys.path.copy())
    judge = AsyncMock()
    monkeypatch.setitem(
        sys.modules,
        "lightrag.llm.openai",
        SimpleNamespace(openai_complete_if_cache=judge),
    )
    cls = runpy.run_path(str(script))["LLMAnswerEvaluator"]
    monkeypatch.setattr(cls, "setup_logging", lambda self: None)
    monkeypatch.setattr(cls, "logger", logging.getLogger(__name__), raising=False)
    config = SimpleNamespace(
        output_dir=tmp_path, max_retries=1, request_timeout=2, api_key="", base_url=""
    )
    return cls(config), judge


@pytest.mark.parametrize(
    "response",
    [
        '{"reasoning": "incorrect",}',
        '{"reasoning": "not accurate", "relevance": 1,}',
        '{"reasoning": "correct answer is 1",}',
        '{"details": {"accuracy": 1},}',
        '{"accuracy": null, "relevance": 1,}',
        '{"accuracy": 0.5,}',
        '{"accuracy": 1, "accuracy": 0,}',
        '{"accuracy": 1, "accuracy":}',
        '{"reasoning": "unknown"}',
        '{"accuracy": true}',
        '{"accuracy": "1"}',
        '{"accuracy": 2}',
    ],
)
def test_unscored_judgment_is_retryable(evaluator, response):
    instance, judge = evaluator
    judge.return_value = response
    result = asyncio.run(instance.evaluate_single_answer("How many?", "five", "ten"))

    assert result["success"] is False
    assert result["accuracy"] is None
    assert result["error"]


@pytest.mark.parametrize("accuracy", [0, 1])
def test_recover_explicit_scores_from_fenced_json(evaluator, accuracy):
    instance, judge = evaluator
    judge.return_value = (
        "Factual match: 1\n```json\n"
        f'{{"reasoning":"incorrect","relevance":1,"accuracy":{accuracy},}}\n```'
    )
    result = asyncio.run(instance.evaluate_single_answer("How many?", "five", "ten"))

    assert result["success"] is True
    assert result["accuracy"] == accuracy
    assert result["relevance"] == 1


def test_fallback_zero_still_produces_a_single_row_report(evaluator, tmp_path):
    instance, judge = evaluator
    judge.return_value = '{"accuracy":0,"relevance" : 1,}'
    qa = tmp_path / "qa.json"
    qa.write_text(
        '[{"question":"How many?", "answer":"ten", "correct_answer":"five"}]',
        encoding="utf-8",
    )
    asyncio.run(instance.evaluate_qa_files([str(qa)]))
    report = (tmp_path / "llm_evaluation_report.md").read_text(encoding="utf-8")
    assert "Accuracy rate: 0.0%" in report


@pytest.mark.parametrize("accuracy, successful", [(False, 1), (0, 2)])
def test_report_after_filtering_unscored_judgments(
    evaluator, tmp_path, accuracy, successful
):
    instance, judge = evaluator
    judge.side_effect = [
        json.dumps(
            {
                "accuracy": accuracy,
                "relevance": 0,
                "completeness": 0,
                "faithfulness": 0,
                "clarity": 0,
                "consistency": 0,
                "overall_score": 0,
            }
        ),
        '{"accuracy":0,"relevance":0.7}',
    ]
    qa = tmp_path / "qa.json"
    qa.write_text('[{"question":"One?"}, {"question":"Two?"}]', encoding="utf-8")
    asyncio.run(instance.evaluate_qa_files([str(qa)]))
    report = (tmp_path / "llm_evaluation_report.md").read_text(encoding="utf-8")
    assert f"Successful evaluations: {successful}" in report
    assert "Accuracy rate: 0.0%" in report
    if successful == 2:
        assert "Average clarity: 0.000" in report
        assert "Average relevance: 0.350" in report


def test_qa_resume_retries_unscored_judgment_then_keeps_zero(evaluator, tmp_path):
    instance, judge = evaluator
    judge.side_effect = ['{"reasoning":"incorrect",}', '{"accuracy":0}']
    qa = tmp_path / "qa.json"
    qa.write_text(
        '[{"question":"How many?", "answer":"ten", "correct_answer":"five"}]',
        encoding="utf-8",
    )
    results = tmp_path / "llm_evaluation_results.json"
    asyncio.run(instance.evaluate_qa_files([str(qa)], "accuracy_only"))
    (first,) = json.loads(results.read_text(encoding="utf-8"))
    assert first["success"] is False
    assert first["accuracy"] is None

    for _ in range(2):
        resumed = type(instance)(instance.config)
        asyncio.run(resumed.evaluate_qa_files([str(qa)], "accuracy_only"))

    assert judge.await_count == 2
    (final,) = json.loads(results.read_text(encoding="utf-8"))
    assert final["success"] is True
    assert final["accuracy"] == 0


@pytest.mark.parametrize(
    "score, completed",
    [(0, True), (1.0, True), (False, False), ("1", False), (2, False)],
)
def test_resume_requires_binary_accuracy(evaluator, score, completed):
    instance, _ = evaluator
    key = ("guide", "How many?", "qa")
    instance.existing_evaluations[key] = {"success": True, "accuracy": score}
    assert instance.is_evaluation_completed(*key) is completed
