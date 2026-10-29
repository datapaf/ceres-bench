"""Per-solution metric snapshots for re-aggregation without re-running containers."""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

from .aggregate import build_cell, environment
from . import registry


def export_solution(rec: dict) -> dict:
    """JSON-serializable fields needed to rebuild aggregate statistics (not full exec/programs)."""
    out: dict = {
        "task_id": rec["task_id"],
        "sample_index": rec["sample_index"],
        "status": rec["status"],
        "error": rec.get("error"),
        "correct": bool(rec.get("correct")),
        "region": rec.get("region"),
    }
    m = rec.get("measure")
    if isinstance(m, dict):
        out["measure"] = {k: m[k] for k in (
            "wall_time_ms", "peak_rss_mb", "cpu_user_ms", "cpu_sys_ms", "cpu_total_ms",
            "cpu_time_ms", "extra_rss_mb", "reason", "startup",
        ) if k in m}
    a = rec.get("analysis")
    if isinstance(a, dict):
        out["analysis"] = {k: a[k] for k in (
            "loc", "cognitive_complexity", "max_paren_nesting_depth",
            "linter_score", "violations_per_100_loc", "error", "versions",
        ) if k in a}
    return out


def import_solution(row: dict) -> dict:
    """Rebuild an in-memory solution record for :func:`aggregate.build_cell`."""
    return {
        "task_id": row["task_id"],
        "sample_index": int(row["sample_index"]),
        "status": row["status"],
        "error": row.get("error"),
        "correct": bool(row.get("correct")),
        "region": row.get("region"),
        "exec": None,
        "measure": row.get("measure"),
        "analysis": row.get("analysis"),
    }


def load_solutions(path: Path) -> list[dict]:
    out: list[dict] = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError as e:
            raise ValueError(f"{path}:{n}: bad solutions record ({e})") from None
    return out


def write_solutions(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def group_solutions(rows: list[dict]) -> dict[tuple[str, str, str], list[dict]]:
    groups: dict[tuple[str, str, str], list[dict]] = defaultdict(list)
    for row in rows:
        groups[(row["endpoint"], row["benchmark"], row["language"])].append(import_solution(row))
    return groups
