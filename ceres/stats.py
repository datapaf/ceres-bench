from __future__ import annotations

import statistics


def describe(values: list[float | None]) -> dict:
    """mean/median/std/n over measured values. n==0 -> null statistics (R10)."""
    v = [x for x in values if x is not None]
    if not v:
        return {"mean": None, "median": None, "std": None, "n": 0}
    return {"mean": round(statistics.fmean(v), 6), "median": round(statistics.median(v), 6),
            "std": round(statistics.pstdev(v), 6) if len(v) > 1 else 0.0, "n": len(v)}


def cohorts(solutions: list[dict], extract) -> dict:
    """Statistics for the all / correct / incorrect cohorts. Errored solutions are excluded (§7)."""
    live = [s for s in solutions if s["status"] == "ok"]
    return {
        "all": describe([extract(s) for s in live]),
        "correct": describe([extract(s) for s in live if s["correct"]]),
        "incorrect": describe([extract(s) for s in live if not s["correct"]]),
    }
