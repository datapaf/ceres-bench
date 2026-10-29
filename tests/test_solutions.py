import json

from ceres.aggregate import build_cell, metric_groups
from ceres import registry
from ceres.solutions import export_solution, import_solution


def test_export_import_roundtrip():
    lang = registry.languages.get("python")()
    rec = {
        "task_id": "t1",
        "sample_index": 0,
        "status": "ok",
        "error": None,
        "correct": True,
        "region": [2, 3],
        "exec": {"build": {"ok": True}, "runs": [{"passed": True}]},
        "measure": {"cpu_time_ms": 1.5, "extra_rss_mb": 0.0, "reason": None},
        "analysis": {"loc": 2, "cognitive_complexity": 1, "linter_score": 0, "violations_per_100_loc": 0.0},
    }
    row = export_solution(rec)
    back = import_solution(row)
    assert back["correct"] and back["measure"]["cpu_time_ms"] == 1.5
    groups = metric_groups("python", [back])
    assert groups["efficiency"]["cpu_time_ms"]["correct"]["median"] == 1.5
