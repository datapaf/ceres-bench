from __future__ import annotations

from pathlib import Path

from ..util import atomic_write_json

SCHEMA_VERSION = "1.0"


def write(out: Path, run_id: str, run_meta: dict, results: dict, per_task: dict) -> None:
    """R14/R16: <run_id>.summary.json and <run_id>.per_task.json share the same `run` block."""
    atomic_write_json(out / f"{run_id}.summary.json",
                      {"schema_version": SCHEMA_VERSION, "artifact": "summary", "run": run_meta, "results": results})
    atomic_write_json(out / f"{run_id}.per_task.json",
                      {"schema_version": SCHEMA_VERSION, "artifact": "per_task", "run": run_meta, "results": per_task})
