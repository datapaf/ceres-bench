"""Per-cell evaluation stages: Assemble -> Execute -> Measure -> Analyze (§4, stages 3-6).

Works on plain dict records so the same code path evaluates model samples and reference solutions.
"""
from __future__ import annotations

import logging
import statistics
from concurrent.futures import ThreadPoolExecutor

from .runner.container import LANG_ASSETS, HARNESS_ASSETS, ContainerError, ContainerRunner
from .util import Cache, file_fingerprint, stable_hash

log = logging.getLogger("ceres")


class _NoTests:
    tests = None
    extra: dict = {}


class _Startup:
    """Start-up baseline of a task: no tests, but the task's measurement data is staged (and may be loaded)."""
    tests = None

    def __init__(self, task):
        self.extra = {k: task.extra[k] for k in ("measure_files", "files_hash") if k in task.extra}


def _median(runs: list[dict], key: str) -> float:
    return statistics.median(r[key] for r in runs)


class Evaluator:
    def __init__(self, runner: ContainerRunner, cache: Cache, repeats: int, parallelism: int, measure_cpuset: str | None):
        self.runner, self.cache = runner, cache
        self.repeats, self.parallelism, self.cpuset = repeats, parallelism, measure_cpuset
        # Bind-mounted host scripts are not part of the image digest; fingerprint them explicitly.
        self._harness_fp = file_fingerprint([HARNESS_ASSETS / "harness.py"])
        self._analyze_fp = file_fingerprint([LANG_ASSETS])

    # ------------------------------------------------------------------ stage 4
    def _execute(self, lang, digest, task, program):
        cfg = self.runner.cfg
        key = stable_hash(["exec", digest, self._harness_fp, lang.plan(program), program, task.tests,
                           cfg.timeout_s, cfg.memory_mb, cfg.cpus, cfg.pids, cfg.output_limit_kb]
                          + ([task.extra["files_hash"]] if task.extra.get("files_hash") else []))
        hit = self.cache.get("exec", key)
        if hit is not None:
            return hit
        res = self.runner.execute(lang, program, task.tests, repeats=1, files=task.extra.get("files"),
                                  copies=task.extra.get("check_files"))
        if not res.get("harness_error"):
            self.cache.put("exec", key, res)
        return res

    # ------------------------------------------------------------------ stage 5
    def _measure(self, lang, digest, task, program):
        cfg = self.runner.cfg
        key = stable_hash(["measure/2", digest, self._harness_fp, lang.plan(program), program, task.tests, self.repeats,
                           self.cpuset, cfg.timeout_s, cfg.memory_mb, cfg.cpus, cfg.pids, cfg.output_limit_kb]
                          + ([task.extra["files_hash"]] if task.extra.get("files_hash") else []))
        hit = self.cache.get("measure", key)
        if hit is not None:
            return hit
        res = self.runner.execute(lang, program, task.tests, repeats=self.repeats, cpuset=self.cpuset,
                                  files=task.extra.get("files"), copies=task.extra.get("measure_files"))
        out = summarize_measurement(res, self.repeats)
        if not res.get("harness_error"):
            self.cache.put("measure", key, out)
        return out

    def _startup(self, lang, digest, task, program) -> dict:
        """Cost of starting the runtime and test framework with no work (the program's 'zero').
        Tasks with measurement data supply their own start-up program (e.g. one that loads the input)."""
        empty = task.extra.get("startup_program") or lang.startup_program(program)
        return self._measure(lang, digest, _Startup(task) if task.extra.get("startup_program") else _NoTests, empty)

    # ------------------------------------------------------------------ stage 6
    def _analyze(self, lang, digest, source):
        key = stable_hash(["analyze", digest, self._analyze_fp, lang.analyzer_script, source])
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
            task = tasks[r["task_id"]]
            m = dict(self._measure(lang, digest, task, r["program"]))
            base = self._startup(lang, digest, task, r["program"])
            runs = len(task.tests) if task.tests else 1      # the runtime starts once per stdin case
            m.update(net_of_startup(m, base, runs))
            if task.extra.get("censor_timeouts"):
                m.update(censor_timeout(m, base, self.runner.cfg.timeout_s))
            r["measure"] = m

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
    null = {"wall_time_ms": None, "peak_rss_mb": None, "cpu_user_ms": None, "cpu_sys_ms": None, "cpu_total_ms": None,
            "repeats": [], "reason": None}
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
    return {"wall_time_ms": _median(runs, "wall_ms"), "peak_rss_mb": _median(runs, "peak_rss_mb"),
            "cpu_user_ms": _median(runs, "cpu_user_ms"), "cpu_sys_ms": _median(runs, "cpu_sys_ms"),
            "cpu_total_ms": statistics.median(r["cpu_user_ms"] + r["cpu_sys_ms"] for r in runs),
            "repeats": per, "reason": None}


def net_of_startup(m: dict, base: dict, runs: int) -> dict:
    """CPU time and memory attributable to the solution: minus `runs` runtime start-ups and the
    runtime's own resident memory. Null when either side is unmeasured (never 0 by default)."""
    cpu, cpu0 = m.get("cpu_total_ms"), base.get("cpu_total_ms")
    rss, rss0 = m.get("peak_rss_mb"), base.get("peak_rss_mb")
    return {"cpu_time_ms": max(0.0, cpu - runs * cpu0) if cpu is not None and cpu0 is not None else None,
            "extra_rss_mb": max(0.0, rss - rss0) if rss is not None and rss0 is not None else None,
            "startup": {"cpu_total_ms": cpu0, "peak_rss_mb": rss0, "reason": base.get("reason")}}


def censor_timeout(m: dict, base: dict, timeout_s: float) -> dict:
    """On efficiency benchmarks a timeout is the slowest outcome, not a missing value: leaving it null
    would drop the efficiency group and spare exactly the slowest correct solutions. Record the
    timeout as a lower bound on CPU time and the largest observed peak RSS."""
    if m.get("reason") != "timeout":
        return {}
    rss0 = base.get("peak_rss_mb")
    peaks = [r["peak_rss_mb"] for r in m.get("repeats") or [] if r.get("peak_rss_mb")]
    return {"cpu_time_ms": timeout_s * 1000.0,
            "extra_rss_mb": max(0.0, max(peaks) - rss0) if peaks and rss0 is not None else None,
            "censored": True}


__all__ = ["Evaluator", "ContainerError", "summarize_measurement", "censor_timeout"]
