"""ceres_score (§6): C x Q with Q the weighted geometric mean of capped quality sub-scores."""
from __future__ import annotations

import math

GROUP_METRICS = {
    "efficiency": ["wall_time_ms", "peak_rss_mb"],
    "readability": None,   # language dependent: cognitive_complexity or max_paren_nesting_depth
    "style": ["violations_per_100_loc"],
}


def sub_score(v: float | None, ref: float | None, cap: float) -> float | None:
    if v is None or ref is None or ref <= 0:
        return None
    r = v / ref
    return min(max(2.0 / (1.0 + r), 0.0), cap)


def required_metrics(readability_metric: str) -> dict[str, list[str]]:
    return {"efficiency": GROUP_METRICS["efficiency"], "readability": [readability_metric],
            "style": GROUP_METRICS["style"]}


def compute(*, normalization: str, C: float | None, n_correct: int, values: dict, refs: dict | None,
            readability_metric: str, score_cfg: dict, normalizer_revision: str | None, min_n: int | None = None) -> dict:
    """values/refs: metric name -> correct-cohort median (or reference value)."""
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
            s = sub_score(values.get(m), (refs or {}).get(m), cap)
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
