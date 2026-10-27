import json

from openpyxl import load_workbook

from ceres import config
from ceres.aggregate import build_cell
from ceres.benchmarks.base import Task
from ceres.cli import main
from ceres import registry
from ceres.reporters import json_reporter, xlsx


def sol(tid, i, correct, wall):
    return {"task_id": tid, "sample_index": i, "status": "ok", "correct": correct, "region": [1, 2],
            "measure": {"wall_time_ms": wall, "peak_rss_mb": 5.0, "cpu_time_ms": wall, "extra_rss_mb": 1.0}, "analysis": {"cognitive_complexity": 2, "loc": 4,
            "linter_score": 1, "violations_per_100_loc": 25.0, "max_paren_nesting_depth": None, "versions": {}}}


def test_cell_and_reports(tmp_path):
    cfg = config.parse({"run_id": "r1", "results_dir": str(tmp_path),
                        "endpoints": [{"id": "e", "type": "openai_compatible", "model": "m"}],
                        "benchmarks": ["humaneval"], "languages": ["python"], "samples_per_task": 2,
                        "normalization": "none"})
    bench, lang = registry.benchmarks.get("humaneval")(), registry.languages.get("python")()
    tasks = [Task("a", "", "", "", ""), Task("b", "", "", "", "")]
    recs = [sol("a", 0, True, 10), sol("a", 1, False, 30), sol("b", 0, False, 20), {**sol("b", 1, False, 1), "status": "errored"}]
    ref = {m: 10 for m in ("cpu_time_ms", "extra_rss_mb", "cognitive_complexity", "violations_per_100_loc")}
    norm = {"mode": "baseline_model", "task_refs": {"a": ref, "b": ref}, "revision": "rev"}
    cell, pt = build_cell(bench=bench, lang=lang, cfg=cfg, tasks=tasks, recs=recs, norm=norm)
    g = cell["metric_groups"]
    assert g["correctness"]["pass@1"] == 0.25 and cell["counts"] == {"tasks": 2, "solutions": 4, "correct": 1, "incorrect": 2, "errored": 1}
    assert g["efficiency"]["wall_time_ms"]["all"]["n"] == 3 and g["efficiency"]["wall_time_ms"]["correct"]["median"] == 10
    assert g["readability"]["max_paren_nesting_depth"] is None
    assert cell["ceres_score"]["ceres_score"] is None            # below min_cohort_n
    assert cell["ceres_score"]["C"] == 0.25 and cell["ceres_score"]["Q"] is not None
    assert pt["b"]["ceres_score"]["reason"] == "no_correct_solution"
    assert cell["ceres_score"]["n_tasks_paired"]["cpu_time_ms"] == 1
    assert pt["a"]["metric_groups"]["efficiency"]["wall_time_ms"]["all"]["n"] == 2

    meta = {"id": "r1"}
    results = {"e": {"endpoint": {"model": "m"}, "benchmarks": {"humaneval": {"languages": {"python": cell}}}}}
    json_reporter.write(tmp_path, "r1", meta, results, {"e": {"benchmarks": {"humaneval": {"languages": {"python": {"tasks": pt}}}}}})
    assert json.loads((tmp_path / "r1.summary.json").read_text())["artifact"] == "summary"
    xl = tmp_path / "metrics.xlsx"
    xlsx.append(xl, cfg, meta, results)
    xlsx.append(xl, cfg, meta, results)                          # append-only: second run adds rows
    wb = load_workbook(xl)
    assert {"Sampling Params", "Correctness", "Wall Time (Correct), ms", "RSS (Correct), mb", "CC  Depth (Correct)",
            "Linter Score (Correct)", "CERES Score"} <= set(wb.sheetnames)
    assert wb["Correctness"].max_row == 4 and wb["Correctness"]["D3"].value == 0.25


def test_cli_dry_run_and_failure(tmp_path, capsys):
    good = tmp_path / "g.yaml"
    good.write_text("run_id: x\nendpoints: [{id: e, type: openai_compatible, model: m}]\nbenchmarks: [humaneval]\nlanguages: [python, d]\n")
    assert main(["run", "--config", str(good), "--dry-run"]) == 0
    assert "humaneval x d" in capsys.readouterr().out
    bad = tmp_path / "b.yaml"
    bad.write_text("run_id: x\nendpoints: [{id: e, type: openai_compatible, model: m}]\nbenchmarks: [swebench]\nlanguages: [racket]\n")
    assert main(["run", "--config", str(bad), "--dry-run"]) == 2
    assert "swebench + racket" in capsys.readouterr().err


def test_swe_cell_task_c_is_any_resolved():
    cfg = config.parse({"run_id": "r1", "results_dir": "/tmp",
                        "endpoints": [{"id": "e", "type": "openai_compatible", "model": "m"}],
                        "benchmarks": ["swebench"], "languages": ["python"], "samples_per_task": 2,
                        "normalization": "none"})
    bench, lang = registry.benchmarks.get("swebench")(), registry.languages.get("python")()
    tasks = [Task("a", "", "", "", ""), Task("b", "", "", "", "")]
    recs = [
        {"task_id": "a", "sample_index": 0, "status": "ok", "correct": False, "region": None,
         "measure": None, "analysis": None},
        {"task_id": "a", "sample_index": 1, "status": "ok", "correct": True, "region": None,
         "measure": None, "analysis": None},
        {"task_id": "b", "sample_index": 0, "status": "ok", "correct": False, "region": None,
         "measure": None, "analysis": None},
        {"task_id": "b", "sample_index": 1, "status": "ok", "correct": False, "region": None,
         "measure": None, "analysis": None},
    ]
    norm = {"mode": "none", "task_refs": {}, "revision": None}
    cell, pt = build_cell(bench=bench, lang=lang, cfg=cfg, tasks=tasks, recs=recs, norm=norm)
    assert cell["metric_groups"]["correctness"]["resolved_rate"] == 0.5
    assert pt["a"]["ceres_score"]["C"] == 1.0
    assert pt["b"]["ceres_score"]["C"] == 0.0
