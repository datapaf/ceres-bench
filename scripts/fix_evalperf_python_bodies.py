"""EvalPerf Python/MBPP: imported generations are body-only (written against the MultiPL-E prompt that
carries the signature), but EvalPerf's MBPP tasks have an empty prefix, so the body never ran as a function.
Prepend the MultiPL-E MBPP prompt (signature + docstring) to such generations.

usage: HF_HUB_OFFLINE=1 python scripts/fix_evalperf_python_bodies.py results/evalperf-models.generations.jsonl OUT.jsonl
"""
from __future__ import annotations

import json
import re
import sys

from ceres import benchmarks as _  # noqa: F401  (registers benchmarks)
from ceres.registry import benchmarks

FENCE = re.compile(r"^(\s*```[a-zA-Z]*\n)(.*)$", re.S)


def main(src: str, dst: str) -> None:
    tasks, _meta = benchmarks.get("mbpp")().load("python")
    prefix = {t.task_id.replace("mbpp_", "Mbpp_", 1): t.prefix for t in tasks}
    fixed = total = 0
    with open(src, encoding="utf-8") as f, open(dst, "w", encoding="utf-8") as out:
        for line in f:
            r = json.loads(line)
            if r["benchmark"] == "evalperf" and r["language"] == "python" and r["task_id"].startswith("Mbpp_") and r.get("text"):
                total += 1
                text = r["text"]
                if not re.search(r"^def\s", text, re.M) and r["task_id"] in prefix:
                    m = FENCE.match(text)
                    r["text"] = (m.group(1) + prefix[r["task_id"]] + m.group(2)) if m else prefix[r["task_id"]] + text
                    fixed += 1
            out.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"MBPP python generations: {total}, prefixed: {fixed}")


if __name__ == "__main__":
    main(*sys.argv[1:3])
