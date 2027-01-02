"""The reproduction script can receive partial scores from the LLM judge."""

import logging
import runpy
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def evaluator(monkeypatch, tmp_path):
    # The script appends to sys.path and loads .env relative to the working directory.
    script = (
        Path(__file__).resolve().parents[1] / "reproduce" / "llm_answer_evaluator.py"
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "path", sys.path.copy())
    monkeypatch.setitem(
        sys.modules,
        "lightrag.llm.openai",
        SimpleNamespace(openai_complete_if_cache=None),
    )
    cls = runpy.run_path(str(script))["LLMAnswerEvaluator"]
    instance = cls.__new__(cls)
    instance.logger = logging.getLogger(__name__)
    instance.config = SimpleNamespace(output_dir=tmp_path)
    return instance


def _report(evaluator, *results):
    evaluator.evaluation_results = [
        {"doc_id": "guide.pdf", "method": "qa", "success": True, **r} for r in results
    ]
    evaluator.generate_evaluation_report(total_time=1)
    return (evaluator.config.output_dir / "llm_evaluation_report.md").read_text(
        encoding="utf-8"
    )


def test_report_with_fallback_scores(evaluator):
    partial = evaluator.create_fallback_evaluation('{"accuracy": 1, "relevance": 0.6,}')
    report = _report(evaluator, partial)

    assert "Accuracy rate: 100.0%" in report
    assert "Average relevance: 0.600" in report
    assert "Average completeness:" not in report


def test_each_metric_uses_only_its_own_observations(evaluator):
    report = _report(
        evaluator,
        {"accuracy": 0, "completeness": 0, "overall_score": None},
        {"accuracy": 1, "completeness": 1, "overall_score": 0.8},
    )

    assert "Accuracy rate: 50.0%" in report
    assert "Average completeness: 0.500" in report
    assert "Average overall score: 0.800" in report
    assert "Average relevance:" not in report


def test_missing_accuracy_is_distinct_from_zero(evaluator):
    report = _report(
        evaluator,
        {"accuracy": None, "relevance": 0},
        {"method": "vlm", "accuracy": 0, "overall_score": 0},
    )

    assert "Average relevance: 0.000" in report
    assert "| qa | 1 | N/A | N/A |" in report
    assert "| vlm | 1 | 0.0% | 0.000 |" in report
    assert "| guide.pdf | qa | 0/0 | N/A |" in report
    assert "| guide.pdf | vlm | 0/1 | 0.0% |" in report
