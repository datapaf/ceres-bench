#!/usr/bin/env python3
"""Rebuild results/all_metrics.xlsx using only tasks present in every model language (d, go, python, racket).

HumanEval: match on HumanEval_<index>. MBPP: match on mbpp_<index>_.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace

# repo root on path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ceres import registry  # noqa: E402
from ceres.aggregate import build_cell  # noqa: E402
from ceres.config import load as load_config  # noqa: E402
from scripts.export_all_metrics_xlsx import (  # noqa: E402
    COLUMNS,
    EXCLUDE_RUN_ID,
    row_from_cell,
    write_metrics_sheet,
)

MODEL_LANGS = ("d", "go", "python", "racket")
BENCHMARKS = ("humaneval", "mbpp")


def task_key(benchmark: str, task_id: str) -> str | None:
    if benchmark == "humaneval":
        m = re.match(r"HumanEval_(\d+)", task_id)
        return m.group(1) if m else None
    if benchmark == "mbpp":
        m = re.match(r"mbpp_(\d+)_", task_id)
        return m.group(1) if m else None
    return None


def intersect_keys(benchmark: str) -> frozenset[str]:
    bench = registry.benchmarks.get(benchmark)()
    keys: set[str] | None = None
    for lang in MODEL_LANGS:
        tasks, _ = bench.load(lang, None, None)
        s = {k for t in tasks if (k := task_key(benchmark, t.task_id))}
        keys = s if keys is None else keys & s
    assert keys is not None
    return frozenset(keys)


def _cohort_median(st: dict | None, passed: bool) -> float | None:
    if not st:
        return None
    for cohort in ("correct" if passed else "incorrect", "all"):
        c = st.get(cohort)
        if isinstance(c, dict) and c.get("n"):
            return c.get("median")
    return None


def per_task_to_rec(task_id: str, td: dict, sample_index: int = 0) -> dict:
    corr = td["correctness"]
    passed = bool(corr["sample_pass"][sample_index]) if sample_index < len(corr.get("sample_pass", [])) else False
    mg = td.get("metric_groups") or {}
    measure, analysis = {}, {}
    eff, read, sty = mg.get("efficiency") or {}, mg.get("readability") or {}, mg.get("style") or {}
    for k in ("cpu_time_ms", "extra_rss_mb", "wall_time_ms", "peak_rss_mb", "cpu_user_ms", "cpu_sys_ms", "cpu_total_ms"):
        v = _cohort_median(eff.get(k), passed)
        if v is not None:
            measure[k] = v
    for k in ("loc", "cognitive_complexity", "max_paren_nesting_depth"):
        v = _cohort_median(read.get(k), passed)
        if v is not None:
            analysis[k] = v
    for k in ("linter_score", "violations_per_100_loc"):
        v = _cohort_median(sty.get(k), passed)
        if v is not None:
            analysis[k] = v
    return {
        "task_id": task_id,
        "sample_index": sample_index,
        "status": "ok",
        "error": None,
        "correct": passed,
        "region": None,
        "exec": None,
        "measure": measure or None,
        "analysis": analysis or None,
    }


def filtered_tasks(benchmark: str, lang: str, allowed: frozenset[str]):
    bench = registry.benchmarks.get(benchmark)()
    tasks, meta = bench.load(lang, None, None)
    filt = [t for t in tasks if task_key(benchmark, t.task_id) in allowed]
    return filt, meta


def load_per_task(results_dir: Path, run_id: str) -> dict:
    data = json.loads((results_dir / f"{run_id}.per_task.json").read_text(encoding="utf-8"))
    return data["results"]


def config_for_run(run_id: str):
    p = ROOT / "examples" / f"eval-{run_id}.yaml"
    if p.is_file():
        return load_config(p)
    summary = json.loads((ROOT / "results" / f"{run_id}.summary.json").read_text(encoding="utf-8"))
    raw = summary["run"]["config"]
    # Minimal config when YAML is missing (should not happen for model runs).
    return SimpleNamespace(
        ceres_score=raw["ceres_score"],
        samples_per_task=raw["samples_per_task"],
        pass_k=raw.get("pass_k"),
        normalization=raw.get("normalization", "absolute"),
        effective_pass_k=lambda: [1],
    )


def tasks_node(results_dir: Path, run_id: str, ep_id: str, benchmark: str, lang: str) -> dict:
    data = load_per_task(results_dir, run_id)
    ep = data.get(ep_id) or next(iter(data.values()))
    return ep["benchmarks"][benchmark]["languages"][lang]["tasks"]


def norm_block(cfg) -> dict:
    mode = getattr(cfg, "normalization", "absolute")
    return {"mode": mode, "task_refs": {}, "revision": None}


def rebuild_cell(
    *,
    benchmark: str,
    lang: str,
    allowed: frozenset[str],
    pt_tasks: dict,
    cfg,
) -> dict:
    bench = registry.benchmarks.get(benchmark)()
    language = registry.languages.get(lang)()
    tasks, meta = filtered_tasks(benchmark, lang, allowed)
    recs = []
    for t in tasks:
        td = pt_tasks[t.task_id]
        for i in range(cfg.samples_per_task):
            recs.append(per_task_to_rec(t.task_id, td, i))
    cell, _ = build_cell(bench=bench, lang=language, cfg=cfg, tasks=tasks, recs=recs, norm=norm_block(cfg))
    cell["dataset"] = {**meta, "task_filter": f"intersection_{len(allowed)}_keys"}
    return cell


def main() -> int:
    results_dir = ROOT / "results"
    he_keys = intersect_keys("humaneval")
    mbpp_keys = intersect_keys("mbpp")
    print(f"humaneval intersection: {len(he_keys)} tasks (by index)")
    print(f"mbpp intersection: {len(mbpp_keys)} tasks (by index)")

    summaries = sorted(results_dir.glob("*-model.summary.json"))
    summaries = [p for p in summaries if not EXCLUDE_RUN_ID.search(p.name.replace(".summary.json", ""))]
    gofix_ids = {p.stem.replace(".summary", "") for p in results_dir.glob("*-gofix.summary.json")}

    cells: dict[tuple, dict] = {}
    for sp in summaries:
        run_id = sp.stem.replace(".summary", "")
        summary = json.loads(sp.read_text(encoding="utf-8"))
        ep_id = next(iter(summary["results"].keys()))
        model = summary["results"][ep_id]["endpoint"]["model"]
        cfg = config_for_run(run_id)
        gofix_id = run_id.replace("-model", "-gofix")
        for benchmark, allowed in (("humaneval", he_keys), ("mbpp", mbpp_keys)):
            for lang in MODEL_LANGS:
                src_run = gofix_id if lang == "go" and gofix_id in gofix_ids else run_id
                tasks_node_data = tasks_node(results_dir, src_run, ep_id, benchmark, lang)
                cell = rebuild_cell(
                    benchmark=benchmark,
                    lang=lang,
                    allowed=allowed,
                    pt_tasks=tasks_node_data,
                    cfg=cfg,
                )
                cells[(run_id, benchmark, lang)] = row_from_cell(run_id, model, benchmark, lang, cell)

    rows = list(cells.values())
    out = results_dir / "all_metrics.xlsx"
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    write_metrics_sheet(ws, rows)
    note = wb.create_sheet("Notes")
    note.append(["humaneval_task_keys", len(he_keys)])
    note.append(["mbpp_task_keys", len(mbpp_keys)])
    note.append(["filter", "tasks whose HumanEval/mbpp index appears in d, go, python, and racket"])
    wb.save(out)
    print(f"wrote {out} ({len(rows)} rows, filtered humaneval/mbpp)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
