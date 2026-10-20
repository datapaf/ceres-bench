"""Stage 7: cohort statistics, native correctness and ceres_score for one LLM x benchmark x language cell."""
from __future__ import annotations

import statistics
from collections import defaultdict

from . import registry
from .score import compute, required_metrics
from .stats import cohorts, describe

CHECKED_GROUPS = ("efficiency", "readability", "style")


def metric_groups(lang_id: str, sols: list[dict]) -> dict:
    out: dict[str, dict] = {g: {} for g in CHECKED_GROUPS}
    for name, cls in sorted(registry.metrics.items()):
        if cls.group not in out:
            continue
        out[cls.group][name] = cohorts(sols, cls().extract) if cls.supports(lang_id) else None
    return out


def correct_medians(groups: dict) -> dict:
    vals = {}
    for g in groups.values():
        for m, st in g.items():
            vals[m] = st["correct"]["median"] if st else None
    return vals


def reference_values(sols: list[dict], lang) -> dict:
    """Median over the (single) reference solution(s) of a task, for each normalizable metric."""
    groups = metric_groups(lang.id, sols)
    return correct_medians(groups)


def cell_reference(task_refs: dict[str, dict], tasks_with_correct: set[str], metrics_needed: list[str]) -> dict:
    out = {}
    for m in metrics_needed:
        v = [r[m] for t, r in task_refs.items() if t in tasks_with_correct and r.get(m) is not None]
        out[m] = statistics.median(v) if v else None
    return out


def build_cell(*, bench, lang, cfg, tasks, recs: list[dict], norm: dict) -> tuple[dict, dict]:
    ks = cfg.effective_pass_k
    score_cfg = cfg.ceres_score
    by_task: dict[str, list[dict]] = defaultdict(list)
    for r in recs:
        by_task[r["task_id"]].append(r)
    flags = {t.task_id: [bool(r["correct"]) for r in sorted(by_task[t.task_id], key=lambda r: r["sample_index"])] for t in tasks}

    needed = [m for ms in required_metrics(lang.readability_metric).values() for m in ms]
    min_n = score_cfg.get("min_cohort_n", 10)

    per_task: dict[str, dict] = {}
    for t in tasks:
        sols = by_task[t.task_id]
        groups = metric_groups(lang.id, sols)
        corr = bench.task_correctness(flags[t.task_id], ks)
        n_ok = sum(1 for s in sols if s["correct"])
        C_task = bench.headline({"pass@1": corr.get("pass@1"), "resolved_rate": (n_ok / len(sols)) if sols else None})
        refs, rev, src = norm["task_refs"].get(t.task_id), norm["revision"], "task"
        if norm["mode"] == "baseline_model" and refs is None:
            refs, src = norm["cell_refs"], "cell_fallback"
        if norm["mode"] != "none" and n_ok == 0:
            sc = compute(normalization=norm["mode"], C=C_task, n_correct=0, values={}, refs=refs,
                         readability_metric=lang.readability_metric, score_cfg=score_cfg, normalizer_revision=rev)
            sc["reason"] = "no_correct_solution"
        else:
            sc = compute(normalization=norm["mode"], C=C_task, n_correct=n_ok, values=correct_medians(groups), refs=refs,
                         readability_metric=lang.readability_metric, score_cfg=score_cfg, normalizer_revision=rev)
        if norm["mode"] == "baseline_model":
            sc["normalizer_source"] = src
        per_task[t.task_id] = {"correctness": corr, "metric_groups": {"correctness": corr, **groups}, "ceres_score": sc}

    groups = metric_groups(lang.id, recs)
    correctness = bench.correctness(flags, ks)
    n_correct = sum(1 for r in recs if r["correct"] and r["status"] == "ok")
    C = bench.headline(correctness)
    sc = compute(normalization=norm["mode"], C=C, n_correct=n_correct, values=correct_medians(groups), refs=norm["cell_refs"],
                 readability_metric=lang.readability_metric, score_cfg=score_cfg, normalizer_revision=norm["revision"], min_n=min_n)

    # per-metric reference values used, for auditability
    if norm["mode"] != "none":
        sc["normalizer_values"] = {m: (norm["cell_refs"] or {}).get(m) for m in needed}

    counts = {"tasks": len(tasks), "solutions": len(recs), "correct": n_correct,
              "incorrect": sum(1 for r in recs if r["status"] == "ok" and not r["correct"]),
              "errored": sum(1 for r in recs if r["status"] == "errored")}
    cell = {"counts": counts, "metric_groups": {"correctness": correctness, **groups}, "ceres_score": sc}
    return cell, per_task


def environment(lang, image: str, digest: str, toolchain: str, recs: list[dict]) -> dict:
    versions = {}
    for r in recs:
        v = (r.get("analysis") or {}).get("versions")
        if v:
            versions = v
            break
    return {"image": image, "image_digest": digest, "toolchain": toolchain,
            "linter": versions.get("linter"), "readability_analyzer": versions.get("readability_analyzer"),
            "readability_metric": lang.readability_metric}


__all__ = ["build_cell", "metric_groups", "correct_medians", "cell_reference", "reference_values", "environment", "describe"]
