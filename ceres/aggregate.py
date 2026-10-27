"""Stage 7: cohort statistics, native correctness and ceres_score for one LLM x benchmark x language cell."""
from __future__ import annotations

from collections import defaultdict

from . import registry
from .score import cell_ratios, compute, compute_absolute, required_metrics, solution_quality, task_ratios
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


def solution_values(sol: dict, readability_metric: str) -> dict:
    names = [m for ms in required_metrics(readability_metric).values() for m in ms]
    return {m: registry.metrics.get(m)().extract(sol) for m in names}


def _absolute_samples(sols: list[dict], rm: str, score_cfg: dict) -> list[dict | None]:
    return [solution_quality(solution_values(s, rm), rm, score_cfg) if s["correct"] else None
            for s in sorted(sols, key=lambda s: s["sample_index"])]


def build_cell(*, bench, lang, cfg, tasks, recs: list[dict], norm: dict) -> tuple[dict, dict]:
    ks = cfg.effective_pass_k
    score_cfg = cfg.ceres_score
    by_task: dict[str, list[dict]] = defaultdict(list)
    for r in recs:
        by_task[r["task_id"]].append(r)
    flags = {t.task_id: [bool(r["correct"]) for r in sorted(by_task[t.task_id], key=lambda r: r["sample_index"])] for t in tasks}

    min_n = score_cfg.get("min_cohort_n", 10)
    rm = lang.readability_metric

    per_task: dict[str, dict] = {}
    paired: list[dict] = []
    absolute = norm["mode"] == "absolute" and bench.kind != "resolved_rate"
    samples: list[list[dict | None]] = []
    for t in tasks:
        sols = by_task[t.task_id]
        groups = metric_groups(lang.id, sols)
        corr = bench.task_correctness(flags[t.task_id], ks)
        n_ok = sum(1 for s in sols if s["correct"])
        # Task-level C: pass@1 for pass@k benches; for SWE, 1.0 iff any sample resolved the instance.
        C_task = bench.headline({"pass@1": corr.get("pass@1"),
                                 "resolved_rate": float(corr["any_passed"]) if sols else None})
        if absolute:
            samples.append(_absolute_samples(sols, rm, score_cfg))
            sc = compute_absolute(C=C_task, per_task=[samples[-1]], n_correct=n_ok, score_cfg=score_cfg)
            sc.pop("scales")                                  # recorded once on the cell
            per_task[t.task_id] = {"correctness": corr, "metric_groups": {"correctness": corr, **groups}, "ceres_score": sc}
            continue
        refs = norm["task_refs"].get(t.task_id)
        ratios = task_ratios(correct_medians(groups), refs, rm) if n_ok else {}
        sc = compute(normalization=norm["mode"], C=C_task, n_correct=n_ok, ratios=ratios,
                     readability_metric=rm, score_cfg=score_cfg, normalizer_revision=norm["revision"])
        if norm["mode"] != "none":
            if n_ok == 0:
                sc["reason"] = "no_correct_solution"
            elif refs is None:
                sc["reason"] = "baseline_has_no_correct_solution"
            sc["ratios"] = ratios
            paired.append(ratios)
        per_task[t.task_id] = {"correctness": corr, "metric_groups": {"correctness": corr, **groups}, "ceres_score": sc}

    groups = metric_groups(lang.id, recs)
    correctness = bench.correctness(flags, ks)
    n_correct = sum(1 for r in recs if r["correct"] and r["status"] == "ok")
    C = bench.headline(correctness)
    if absolute:
        sc = compute_absolute(C=C, per_task=samples, n_correct=n_correct, score_cfg=score_cfg, min_n=min_n)
        return _cell(tasks, recs, n_correct, correctness, groups, sc), per_task
    ratios, n_pairs = cell_ratios(paired, rm)
    sc = compute(normalization=norm["mode"], C=C, n_correct=n_correct, ratios=ratios,
                 readability_metric=rm, score_cfg=score_cfg, normalizer_revision=norm["revision"], min_n=min_n)
    if norm["mode"] != "none":
        # geometric mean of per-task model/baseline ratios and how many tasks each one rests on
        sc["ratios"], sc["n_tasks_paired"] = ratios, n_pairs

    return _cell(tasks, recs, n_correct, correctness, groups, sc), per_task


def _cell(tasks, recs, n_correct, correctness, groups, sc) -> dict:
    counts = {"tasks": len(tasks), "solutions": len(recs), "correct": n_correct,
              "incorrect": sum(1 for r in recs if r["status"] == "ok" and not r["correct"]),
              "errored": sum(1 for r in recs if r["status"] == "errored")}
    return {"counts": counts, "metric_groups": {"correctness": correctness, **groups}, "ceres_score": sc}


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


__all__ = ["build_cell", "metric_groups", "correct_medians", "environment", "describe"]
