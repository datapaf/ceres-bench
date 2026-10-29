#!/usr/bin/env python3
"""Recompute Go cognitive_complexity in per_task.json where the old brace analyzer left it null.

Older cc.py treated `interface{}` in a Go result type as a block and closed the function on its
header line, so the region had no overlapping function -> null CC -> solution counted in n_partial.
brace_cc is dependency-free, so the fix runs on the host from the cached generations.
usage: python scripts/fix_go_cc.py RUN_ID [RUN_ID...]   (writes RUN_ID.per_task.json, keeps .bak)
"""
from __future__ import annotations

import json
import shutil
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "ceres" / "languages" / "assets"))

from cc import brace_cc  # noqa: E402
from ceres import registry  # noqa: E402

RESULTS = ROOT / "results"


def stats(xs: list) -> dict:
    if not xs:
        return {"mean": None, "median": None, "std": None, "n": 0}
    return {"mean": float(statistics.fmean(xs)), "median": statistics.median(xs),
            "std": float(statistics.pstdev(xs)), "n": len(xs)}


def fix_run(run_id: str) -> int:
    path = RESULTS / f"{run_id}.per_task.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    gens: dict[tuple, dict[int, str]] = {}
    for line in (RESULTS / f"{run_id}.generations.jsonl").open(encoding="utf-8"):
        g = json.loads(line)
        if g["language"] == "go":
            gens.setdefault((g["benchmark"], g["task_id"]), {})[g["sample_index"]] = g["text"]
    lang = registry.languages.get("go")()
    fixed = 0
    for ep in data["results"].values():
        for bname, bnode in ep["benchmarks"].items():
            node = bnode["languages"].get("go")
            if not node:
                continue
            tasks = {t.task_id: t for t in registry.benchmarks.get(bname)().load("go", None, None)[0]}
            for tid, td in node["tasks"].items():
                read = td["metric_groups"]["readability"]
                cc_all, loc_all = read["cognitive_complexity"]["all"], read["loc"]["all"]
                if cc_all["n"] >= loc_all["n"]:
                    continue
                passes = td["correctness"]["sample_pass"]
                vals = {True: [], False: []}
                for i, text in sorted(gens.get((bname, tid), {}).items()):
                    a = lang.assemble(tasks[tid], text, "chat")
                    if a["error"]:
                        continue
                    fns = brace_cc(lang.analysis_source(a["program"]), "go")
                    cc = lang.summarize_analysis({"functions": fns}, a["program"], a["region"])["cognitive_complexity"]
                    if cc is not None:
                        vals[bool(passes[i]) if i < len(passes) else False].append(cc)
                new = {"all": stats(vals[True] + vals[False]), "correct": stats(vals[True]),
                       "incorrect": stats(vals[False])}
                if new["all"]["n"] > cc_all["n"]:
                    read["cognitive_complexity"] = new
                    fixed += 1
                    print(f"  {run_id} {bname} {tid}: cc={new['all']['median']}")
    if fixed:
        shutil.copy2(path, path.with_suffix(".json.bak"))
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return fixed


if __name__ == "__main__":
    for r in sys.argv[1:]:
        print(f"{r}: fixed {fix_run(r)} tasks")
