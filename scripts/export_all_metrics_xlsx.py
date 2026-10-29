#!/usr/bin/env python3
"""Build results/all_metrics.xlsx from summary JSON (non-smoke runs, compact columns; `*-go` runs use normalization none and are excluded)."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

# Skip smoke / debug runs (still present in metrics.xlsx from ceres runs).
EXCLUDE_RUN_ID = re.compile(
    r"(^smoke[-_]|[-_]smoke|smoke-full|go-smoke|-go$)",
    re.I,
)

# One row per benchmark × language; columns chosen for reporting (not full cache dump).
COLUMNS = [
    "run_id",
    "model",
    "benchmark",
    "language",
    "count_tasks",
    "count_correct",
    "count_incorrect",
    "count_errored",
    "n_partial",
    "pass@1",
    "ceres_score",
    "C",
    "S_E",
    "S_R",
    "S_S",
    "Q",
    "cpu_time_ms_correct_median",
    "extra_rss_mb_correct_median",
    "readability_correct_median",
    "linter_score_correct_median",
    "violations_per_100_loc_correct_median",
]


def _median_correct(group: dict | None, metric: str) -> float | None:
    if not group or metric not in group:
        return None
    st = group[metric].get("correct")
    return st.get("median") if isinstance(st, dict) else None


def row_from_cell(run_id: str, model: str, bench: str, lang: str, cell: dict) -> dict:
    g = cell.get("metric_groups") or {}
    corr = g.get("correctness") or {}
    cs = cell.get("ceres_score") or {}
    counts = cell.get("counts") or {}
    read = g.get("readability") or {}
    read_met = "max_paren_nesting_depth" if lang == "racket" else "cognitive_complexity"
    sty = g.get("style") or {}
    eff = g.get("efficiency") or {}
    return {
        "run_id": run_id,
        "model": model,
        "benchmark": bench,
        "language": lang,
        "count_tasks": counts.get("tasks"),
        "count_correct": counts.get("correct"),
        "count_incorrect": counts.get("incorrect"),
        "count_errored": counts.get("errored"),
        "n_partial": cs.get("n_partial"),  # correct solutions scored without some group (no measurement)
        "pass@1": corr.get("pass@1", corr.get("resolved_rate")),
        "ceres_score": cs.get("ceres_score"),
        "C": cs.get("C"),
        "S_E": cs.get("S_E"),
        "S_R": cs.get("S_R"),
        "S_S": cs.get("S_S"),
        "Q": cs.get("Q"),
        "cpu_time_ms_correct_median": _median_correct(eff, "cpu_time_ms"),
        "extra_rss_mb_correct_median": _median_correct(eff, "extra_rss_mb"),
        "readability_correct_median": _median_correct(read, read_met),
        "linter_score_correct_median": _median_correct(sty, "linter_score"),
        "violations_per_100_loc_correct_median": _median_correct(sty, "violations_per_100_loc"),
    }


def rows_from_summary(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    run_id = (data.get("run") or {}).get("id") or path.stem.replace(".summary", "")
    if EXCLUDE_RUN_ID.search(run_id):
        return []
    out: list[dict] = []
    for ep in (data.get("results") or {}).values():
        model = (ep.get("endpoint") or {}).get("model")
        for bench, bnode in (ep.get("benchmarks") or {}).items():
            for lang, cell in (bnode.get("languages") or {}).items():
                out.append(row_from_cell(run_id, model, bench, lang, cell))
    return out


def write_metrics_sheet(ws, rows: list[dict]) -> None:
    ws.title = "Metrics"
    ws.append(COLUMNS)
    for c in ws[1]:
        c.font = Font(bold=True)
    for r in sorted(rows, key=lambda x: (x["run_id"], x["benchmark"], x["language"])):
        ws.append([r.get(c) for c in COLUMNS])
    for i, name in enumerate(COLUMNS, 1):
        ws.column_dimensions[get_column_letter(i)].width = min(22, max(10, len(name) + 1))


def main(argv: list[str]) -> int:
    results_dir = Path(argv[1]) if len(argv) > 1 else Path("results")
    out_path = results_dir / "all_metrics.xlsx"
    summaries = sorted(results_dir.glob("*.summary.json"))
    if not summaries:
        print(f"no *.summary.json under {results_dir}", file=sys.stderr)
        return 1

    # `<name>-gofix` runs re-score Go cells after the Go style fix; they replace the same cells of
    # `<name>-model` (rows keyed by run, benchmark, language).
    cells: dict[tuple, dict] = {}
    used = 0
    for p in sorted(summaries, key=lambda p: p.name.endswith("-gofix.summary.json")):
        chunk = rows_from_summary(p)
        if chunk:
            used += 1
        for r in chunk:
            if r["run_id"].endswith("-gofix"):
                r = {**r, "run_id": r["run_id"][: -len("-gofix")] + "-model"}
            cells[(r["run_id"], r["benchmark"], r["language"])] = r
    all_rows = list(cells.values())

    wb = Workbook()
    write_metrics_sheet(wb.active, all_rows)
    wb.save(out_path)
    print(f"wrote {out_path} ({len(all_rows)} rows from {used} runs, excluded smoke/debug)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
