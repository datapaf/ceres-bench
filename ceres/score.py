"""ceres_score (§6): C x Q with Q the weighted geometric mean of capped quality sub-scores.

Sub-scores come from ratios r = model / baseline of lower-is-better metrics. A cell's ratio is the
geometric mean of *per-task* ratios over tasks both sides solved, so every task is compared with
itself; comparing pooled medians would reward models that only solve easy (short, cheap) tasks.
"""
from __future__ import annotations

import math

GROUP_METRICS = {
    "efficiency": ["cpu_time_ms", "extra_rss_mb"],
    "readability": None,   # language dependent: cognitive_complexity or max_paren_nesting_depth
    "style": ["violations_per_100_loc"],
}

# Additive smoothing per metric: r = (v + k) / (ref + k). Keeps ratios defined at 0 (clean lint,
# branch-free body, no extra memory) and treats differences well below k as noise.
SMOOTHING = {
    "cpu_time_ms": 10.0,
    "extra_rss_mb": 2.0,
    "cognitive_complexity": 1.0,
    "max_paren_nesting_depth": 1.0,
    "violations_per_100_loc": 1.0,
}


def ratio(metric: str, v: float | None, ref: float | None) -> float | None:
    if v is None or ref is None:
        return None
    k = SMOOTHING.get(metric, 0.0)
    v, ref = v + k, ref + k
    if ref <= 0 or v < 0:
        return None
    return v / ref


def geomean(xs: list[float]) -> float | None:
    xs = [x for x in xs if x is not None]
    if not xs:
        return None
    if any(x == 0 for x in xs):
        return 0.0
    return math.exp(sum(math.log(x) for x in xs) / len(xs))


def sub_score(r: float | None, cap: float) -> float | None:
    if r is None:
        return None
    return min(max(2.0 / (1.0 + r), 0.0), cap)


def required_metrics(readability_metric: str) -> dict[str, list[str]]:
    return {"efficiency": GROUP_METRICS["efficiency"], "readability": [readability_metric],
            "style": GROUP_METRICS["style"]}


def task_ratios(values: dict, refs: dict | None, readability_metric: str) -> dict[str, float | None]:
    """Per-task ratios from the task's correct-cohort medians and the baseline's for the same task."""
    refs = refs or {}
    return {m: ratio(m, values.get(m), refs.get(m))
            for ms in required_metrics(readability_metric).values() for m in ms}


def cell_ratios(per_task: list[dict[str, float | None]], readability_metric: str) -> tuple[dict, dict]:
    """(metric -> geometric mean of per-task ratios, metric -> number of paired tasks)."""
    out, n = {}, {}
    for ms in required_metrics(readability_metric).values():
        for m in ms:
            xs = [r[m] for r in per_task if r.get(m) is not None]
            out[m], n[m] = geomean(xs), len(xs)
    return out, n


# ---------------------------------------------------------------- absolute (no baseline, no reference)
# Value at which a metric's quality factor is 0.5: s = 1 / (1 + v / tau). Fixed scale constants, not references.
DEFAULT_SCALES = {
    "cpu_time_ms": 100.0,
    "extra_rss_mb": 32.0,
    "cognitive_complexity": 15.0,       # SonarSource's default per-function threshold
    "max_paren_nesting_depth": 8.0,
    "violations_per_100_loc": 10.0,
}


def solution_quality(values: dict, readability_metric: str, score_cfg: dict) -> dict:
    """q in (0, 1] for one correct solution: weighted geometric mean of the available group factors.
    A group with no measurement (e.g. unstable timing) is left out and the weights renormalised."""
    scales = {**DEFAULT_SCALES, **(score_cfg.get("scales") or {})}
    weights = score_cfg.get("weights", {})
    groups = {}
    for g, mets in required_metrics(readability_metric).items():
        fs = [1.0 / (1.0 + max(values[m], 0.0) / scales[m]) for m in mets if values.get(m) is not None]
        groups[g] = math.exp(sum(math.log(f) for f in fs) / len(fs)) if len(fs) == len(mets) else None
    active = {g: float(weights.get(g, 1)) for g, s in groups.items() if s is not None and float(weights.get(g, 1)) > 0}
    q = (math.exp(sum(w * math.log(groups[g]) for g, w in active.items()) / sum(active.values()))
         if active else None)
    return {"q": q, "partial": len(active) < sum(1 for g in groups if float(weights.get(g, 1)) > 0), **groups}


def compute_absolute(*, C: float | None, per_task: list[list[dict | None]], n_correct: int,
                     score_cfg: dict, min_n: int | None = None) -> dict:
    """ceres_score = -ln P, P = mean over tasks of mean over samples of [correct] * q (quality-weighted pass@1).

    Lower is better, 0 is ideal, unbounded above. It splits exactly into
    penalty_correctness = -ln pass@1 and penalty_quality = -ln (P / pass@1).
    per_task: for every task, one entry per sample: solution_quality(...) if correct else None.
    """
    block = {"normalization": "absolute", "C": C, "S_E": None, "S_R": None, "S_S": None, "Q": None,
             "quality_weighted_pass": None, "penalty_correctness": None, "penalty_quality": None,
             "ceres_score": None, "lower_is_better": True, "cohort": "correct", "n_correct": n_correct,
             "scales": {**DEFAULT_SCALES, **(score_cfg.get("scales") or {})}}
    if not per_task:
        block["reason"] = "no_tasks"
        return block
    correct = [s for task in per_task for s in task if s is not None]
    if any(s["q"] is None for s in correct):
        block["reason"] = "missing_inputs"
        block["n_unmeasured"] = sum(1 for s in correct if s["q"] is None)
        return block
    for g, key in (("efficiency", "S_E"), ("readability", "S_R"), ("style", "S_S")):
        xs = [s[g] for s in correct if s.get(g) is not None]
        block[key] = sum(xs) / len(xs) if xs else None
    block["n_partial"] = sum(1 for s in correct if s["partial"])
    P = sum(sum(s["q"] for s in task if s is not None) / len(task) for task in per_task if task) / len(per_task)
    block["quality_weighted_pass"] = P
    if P <= 0:
        block["reason"] = "no_correct_solution"
        return block
    block["Q"] = P / C if C else None
    block["penalty_correctness"] = -math.log(C) if C else None
    block["penalty_quality"] = -math.log(block["Q"]) if block["Q"] else None
    if min_n is not None and n_correct < min_n:
        block["reason"] = f"correct_cohort_below_min_cohort_n({min_n})"
        return block
    block["ceres_score"] = -math.log(P)
    return block


def compute(*, normalization: str, C: float | None, n_correct: int, ratios: dict[str, float | None],
            readability_metric: str, score_cfg: dict, normalizer_revision: str | None, min_n: int | None = None) -> dict:
    """ratios: metric -> model/baseline ratio (task-level or the cell's per-task geometric mean)."""
    block = {"normalization": normalization, "C": C, "S_E": None, "S_R": None, "S_S": None, "Q": None,
             "ceres_score": None, "cohort": "correct", "n_correct": n_correct}
    if normalization != "none":
        block["normalizer_revision"] = normalizer_revision
    if normalization == "none":
        block["reason"] = "normalization_disabled"
        return block
    cap = float(score_cfg.get("sub_score_cap", 1.25))
    weights = score_cfg.get("weights", {})
    missing: list[str] = []
    groups: dict[str, float | None] = {}
    for g, mets in required_metrics(readability_metric).items():
        subs = []
        for m in mets:
            s = sub_score(ratios.get(m), cap)
            if s is None:
                missing.append(m)
            subs.append(s)
        groups[g] = None if any(s is None for s in subs) else sum(subs) / len(subs)
    block["S_E"], block["S_R"], block["S_S"] = groups["efficiency"], groups["readability"], groups["style"]

    active = {g: float(weights.get(g, 1)) for g in groups if float(weights.get(g, 1)) > 0}
    if missing and any(groups[g] is None for g in active):
        block["reason"] = "missing_inputs"
        block["missing"] = sorted(set(missing))
        return block
    wsum = sum(active.values())
    if wsum == 0:
        block["reason"] = "all_weights_zero"
        return block
    q = 0.0 if any(groups[g] == 0 for g in active) else math.exp(sum(w * math.log(groups[g]) for g, w in active.items()) / wsum)
    block["Q"] = q
    if min_n is not None and n_correct < min_n:
        block["reason"] = f"correct_cohort_below_min_cohort_n({min_n})"
        return block
    if C is None:
        block["reason"] = "missing_correctness"
        return block
    block["ceres_score"] = C * q
    return block
