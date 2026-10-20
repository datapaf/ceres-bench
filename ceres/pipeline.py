"""Per-cell evaluation stages: Assemble -> Execute -> Measure -> Analyze (§4, stages 3-6).

Works on plain dict records so the same code path evaluates model samples and reference solutions.
"""
from __future__ import annotations

import logging
import statistics
from concurrent.futures import ThreadPoolExecutor

from .runner.container import ContainerError, ContainerRunner
from .util import Cache, stable_hash

log = logging.getLogger("ceres")


class Evaluator:
    def __init__(self, runner: ContainerRunner, cache: Cache, repeats: int, parallelism: int, measure_cpuset: str | None):
        self.runner, self.cache = runner, cache
        self.repeats, self.parallelism, self.cpuset = repeats, parallelism, measure_cpuset

    # ------------------------------------------------------------------ stage 4
    def _execute(self, lang, digest, task, program):
        key = stable_hash(["exec", digest, program, task.tests, self.runner.cfg.timeout_s, self.runner.cfg.memory_mb])

        hit = self.cache.get("exec", key)
        if hit is not None:
            return hit
        res = self.runner.execute(lang, program, task.tests, repeats=1)
        if not res.get("harness_error"):
            self.cache.put("exec", key, res)
        return res

    # ------------------------------------------------------------------ stage 5
    def _measure(self, lang, digest, task, program):
        key = stable_hash(["measure", digest, program, task.tests, self.repeats, self.cpuset, self.runner.cfg.timeout_s])
        hit = self.cache.get("measure", key)
        if hit is not None:
            return hit
        res = self.runner.execute(lang, program, task.tests, repeats=self.repeats, cpuset=self.cpuset)
        out = summarize_measurement(res, self.repeats)
        if not res.get("harness_error"):
            self.cache.put("measure", key, out)
        return out

    # ------------------------------------------------------------------ stage 6
    def _analyze(self, lang, digest, source):
        key = stable_hash(["analyze", digest, source])
        hit = self.cache.get("analyze", key)
        if hit is not None:
            return hit
        res = self.runner.analyze(lang, source)
        if "error" not in res:
            self.cache.put("analyze", key, res)
        return res

    def process(self, lang, items: list[dict], tasks: dict) -> list[dict]:
        """items: [{task_id, sample_index, program, region, error}] -> solution records."""
        digest = self.runner.digest(self.runner.image_for(lang))
        recs = [{"task_id": it["task_id"], "sample_index": it["sample_index"], "status": "errored" if it["error"] else "ok",
                 "error": it["error"], "correct": False, "region": it["region"], "program": it["program"],
                 "exec": None, "measure": None, "analysis": None} for it in items]
        live = [r for r in recs if r["status"] == "ok"]

        def do_exec(r):
            r["exec"] = self._execute(lang, digest, tasks[r["task_id"]], r["program"])
            if r["exec"].get("harness_error"):
                r["status"], r["error"] = "errored", "harness_error"
                log.warning("harness error: %s", r["exec"]["build"]["stderr"][-300:])
                return
            runs = r["exec"]["runs"]
            r["correct"] = bool(r["exec"]["build"]["ok"] and runs and runs[0]["passed"])

        log.info("  execute: %d solutions", len(live))
        with ThreadPoolExecutor(self.parallelism) as ex:
            list(ex.map(do_exec, live))
        live = [r for r in live if r["status"] == "ok"]

        # Measurement is serialized (concurrency 1) on a pinned CPU budget (R7).
        todo = [r for r in live if r["exec"]["build"]["ok"] and r["exec"]["runs"]
                and not r["exec"]["runs"][0]["timed_out"] and r["exec"]["runs"][0]["exit"] >= 0]
        log.info("  measure: %d solutions (serial, %d repeats)", len(todo), self.repeats)
        for r in todo:
            r["measure"] = self._measure(lang, digest, tasks[r["task_id"]], r["program"])

        def do_analyze(r):
            raw = self._analyze(lang, digest, lang.analysis_source(r["program"]))
            r["analysis"] = lang.summarize_analysis(raw, r["program"], r["region"])
            r["analysis"]["error"] = raw.get("error")

        log.info("  analyze: %d solutions", len(live))
        with ThreadPoolExecutor(self.parallelism) as ex:
            list(ex.map(do_analyze, live))
        for r in recs:
            r.pop("program")  # keep records small; programs live in the exec cache
        return recs


def summarize_measurement(res: dict, repeats: int) -> dict:
    """Median over repeats; null (not zero) for timeouts, crashes, or non-deterministic behaviour (R7)."""
    null = {"wall_time_ms": None, "peak_rss_mb": None, "cpu_user_ms": None, "cpu_sys_ms": None, "repeats": [], "reason": None}
    runs = res.get("runs") or []
    if not res.get("build", {}).get("ok") or not runs:
        return {**null, "reason": "build_failed"}
    per = [{k: r[k] for k in ("wall_ms", "peak_rss_mb", "cpu_user_ms", "cpu_sys_ms", "exit", "timed_out", "out_hash")} for r in runs]
    if any(r["timed_out"] for r in runs):
        return {**null, "repeats": per, "reason": "timeout"}
    if any(r["exit"] < 0 for r in runs):
        return {**null, "repeats": per, "reason": "crash"}
    if len(runs) < repeats:
        return {**null, "repeats": per, "reason": "incomplete"}
    if len({(r["out_hash"], r["exit"], r["passed"]) for r in runs}) > 1:
        return {**null, "repeats": per, "reason": "nondeterministic"}
    med = lambda k: statistics.median(r[k] for r in runs)  # noqa: E731
    return {"wall_time_ms": med("wall_ms"), "peak_rss_mb": med("peak_rss_mb"), "cpu_user_ms": med("cpu_user_ms"),
            "cpu_sys_ms": med("cpu_sys_ms"), "repeats": per, "reason": None}


__all__ = ["Evaluator", "ContainerError", "summarize_measurement"]
