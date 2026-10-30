"""Cross-model comparison for one benchmark x language: quality on the common solved cohort, with CIs.

A cell's Q averages q over the tasks *that model* solved, so a weak model that only solves easy,
short tasks gets a high Q. Here every model is scored on the same tasks (solved by all models),
and every figure carries a bootstrap CI over tasks, so differences can be told apart from noise.
"""
from __future__ import annotations

import random
from itertools import combinations

from .score import SMOOTHING

GROUPS = ("q", "S_E", "S_R", "S_S")
MIN_COMMON = 30


def task_entry(task: dict, readability_metric: str) -> dict:
    """Per-task view of a build_cell per_task record: pass@1, quality factors, raw correct medians."""
    sc = task.get("ceres_score") or {}
    mg = task.get("metric_groups") or {}
    raw = {}
    for g in ("efficiency", "readability", "style"):
        for m, st in (mg.get(g) or {}).items():
            if st and (m in SMOOTHING) and (g != "readability" or m == readability_metric):
                raw[m] = (st.get("correct") or {}).get("median")
    solved = bool(sc.get("Q") is not None)
    return {"pass@1": (task.get("correctness") or {}).get("pass@1") or 0.0,
            "q": sc.get("Q") if solved else None,
            **{k: sc.get(k) if solved else None for k in ("S_E", "S_R", "S_S")},
            "raw": raw if solved else {}}


def _mean(xs: list[float]) -> float | None:
    return sum(xs) / len(xs) if xs else None


def bootstrap_ci(cols: list[list[float]], stat, n_boot: int, seed: int, alpha: float = 0.05):
    """Percentile CI of stat(resampled cols); cols are aligned per task and resampled together."""
    n = len(cols[0]) if cols else 0
    if n == 0:
        return None, None
    rng = random.Random(seed)
    vals = []
    for _ in range(n_boot):
        idx = [rng.randrange(n) for _ in range(n)]
        vals.append(stat(*[[c[i] for i in idx] for c in cols]))
    vals.sort()
    return vals[int(alpha / 2 * n_boot)], vals[min(n_boot - 1, int((1 - alpha / 2) * n_boot))]


def compare_cell(per_model: dict[str, dict[str, dict]], *, n_boot: int = 2000, seed: int = 0,
                 min_common: int = MIN_COMMON) -> dict:
    """per_model: model -> task_id -> task_entry. Tasks missing for a model count as unsolved."""
    models = sorted(per_model)
    tasks = sorted(set().union(*(per_model[m].keys() for m in models)))
    common = [t for t in tasks if all(per_model[m].get(t, {}).get("q") is not None for m in models)]
    reliable = len(common) >= min_common

    rows = []
    for m in models:
        p = [per_model[m].get(t, {}).get("pass@1", 0.0) for t in tasks]
        lo, hi = bootstrap_ci([p], _mean, n_boot, seed)
        row = {"model": m, "n_tasks": len(tasks), "n_common": len(common), "reliable": reliable,
               "pass@1": _mean(p), "pass@1_lo": lo, "pass@1_hi": hi}
        for g in GROUPS:
            xs = [per_model[m][t][g] for t in common]
            ok = all(x is not None for x in xs) and xs
            row[f"{g}_common"] = _mean(xs) if ok else None
            row[f"{g}_common_lo"], row[f"{g}_common_hi"] = (bootstrap_ci([xs], _mean, n_boot, seed) if ok else (None, None))
        own = [e["q"] for e in per_model[m].values() if e.get("q") is not None]
        row["q_own"] = _mean(own)
        rows.append(row)

    pairs = []
    for a, b in combinations(models, 2):
        qa = [per_model[a][t]["q"] for t in common]
        qb = [per_model[b][t]["q"] for t in common]
        d = _mean([x - y for x, y in zip(qa, qb)])
        lo, hi = bootstrap_ci([qa, qb], lambda x, y: _mean([i - j for i, j in zip(x, y)]), n_boot, seed)
        pairs.append({"model_a": a, "model_b": b, "n_common": len(common), "delta_q": d, "lo": lo, "hi": hi,
                      "significant": bool(lo is not None and (lo > 0 or hi < 0)) and reliable})

    return {"n_tasks": len(tasks), "n_common": len(common), "reliable": reliable,
            "models": rows, "pairs": pairs, "discrimination": discrimination(per_model, models, common)}


def discrimination(per_model: dict, models: list[str], common: list[str]) -> list[dict]:
    """How often a raw metric separates models on the same task by more than its smoothing constant.

    A metric whose spread across models stays below k on nearly every task (e.g. lint violations that
    are 0 everywhere, sub-millisecond CPU time) cannot rank models, whatever its sub-score says."""
    out = []
    metrics = sorted({m for mod in models for t in common for m in per_model[mod][t]["raw"]})
    for metric in metrics:
        k = SMOOTHING[metric]
        spread, n = [], 0
        for t in common:
            vs = [per_model[mod][t]["raw"].get(metric) for mod in models]
            if any(v is None for v in vs):
                continue
            n += 1
            spread.append(max(vs) - min(vs))
        out.append({"metric": metric, "n_tasks": n, "smoothing_k": k,
                    "share_tasks_spread_gt_k": _mean([1.0 if s > k else 0.0 for s in spread]),
                    "median_spread": sorted(spread)[len(spread) // 2] if spread else None})
    return out
