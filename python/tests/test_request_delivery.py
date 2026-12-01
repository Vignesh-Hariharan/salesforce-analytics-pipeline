"""Regression tests for delivery counts and scheduled retry eligibility."""
import ast
from pathlib import Path

import yaml

from main import _build_asana_comment


def test_attachment_count():
    result = {"records_processed": 3}
    for count, expected in [(0, "No charts attached."), (1, "See 1 chart attached."), (2, "See 2 charts attached.")]:
        assert expected in _build_asana_comment("sales-pipeline-health", "run", result, count)


def test_failed_request_requires_explicit_retry():
    path = Path(__file__).resolve().parents[2] / "kestra" / "flows" / "asana-poller.yml"
    source = yaml.safe_load(path.read_text())["tasks"][0]["script"]
    node = next(n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef) and n.name == "retry_allowed")
    scope = {}
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(path), "exec"), scope)
    allowed = scope["retry_allowed"]
    failure = {"created_at": "2026-01-02", "text": "Automated analysis failed.\nError"}
    retry = {"created_at": "2026-01-03", "text": "Retry analytics"}
    assert allowed([])
    assert not allowed([failure])
    assert allowed([retry, failure])
    assert not allowed([retry, {**failure, "created_at": "2026-01-04"}])
