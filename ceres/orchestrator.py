"""Orchestrator: resolve -> generate -> assemble -> execute -> measure -> analyze -> aggregate -> report."""
from __future__ import annotations

import datetime as dt
import json
import logging
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import __version__, registry
from .aggregate import build_cell, cell_reference, environment, reference_values
from .benchmarks.base import Task
from .config import Config, validate_matrix
from .pipeline import Evaluator
from .providers.base import GenRequest
from .reporters import json_reporter, xlsx
from .runner.container import ContainerRunner
from .score import required_metrics
from .util import Cache, stable_hash

log = logging.getLogger("ceres")


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def dry_run_matrix(cfg: Config) -> list[dict]:
    pairs = validate_matrix(cfg)
    rows = []
    for ep in cfg.endpoints:
        for b, l in pairs:
            lang = registry.languages.get(l)()
            rows.append({"endpoint": ep.id, "model": ep.model, "type": ep.type, "mode": ep.mode, "benchmark": b, "language": l,
                         "samples_per_task": cfg.samples_per_task, "repeats": cfg.repeats_per_solution,
                         "image": cfg.execution.images.get(l, lang.image), "normalization": cfg.normalization})
    return rows


class Orchestrator:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.out = Path(cfg.results_dir)
        self.rundir = self.out / cfg.run_id
        self.cache = Cache(self.rundir / "cache")
        self.runner = ContainerRunner(cfg.execution)
        self.evaluator = Evaluator(self.runner, self.cache, cfg.repeats_per_solution, cfg.execution.concurrency,
                                   cfg.execution.measure_cpuset)
        self._datasets: dict[tuple[str, str], tuple[list[Task], dict]] = {}
        self._baseline: tuple[dict, dict] | None = None

    # ------------------------------------------------------------------ run
    def run(self) -> dict:
        cfg = self.cfg
        pairs = validate_matrix(cfg)                       # stage 1: fail fast
        started = now()
        results: dict = {}
        per_task: dict = {}
        for b, l in pairs:
            bench = registry.benchmarks.get(b)()
            lang = registry.languages.get(l)()
            log.info("== %s / %s", b, l)
            tasks, meta = self._dataset(bench, b, l)
            tasks_by_id = {t.task_id: t for t in tasks}
            ref_vals = self._reference_values(bench, lang, tasks, tasks_by_id, meta) if cfg.normalization == "reference_solution" else None
            for ep in cfg.endpoints:
                log.info("-- endpoint %s", ep.id)
                node = results.setdefault(ep.id, {"endpoint": {"type": ep.type, "model": ep.model, "base_url": ep.base_url,
                                                               "mode": ep.mode}, "benchmarks": {}})
                pt_node = per_task.setdefault(ep.id, {"endpoint": node["endpoint"], "benchmarks": {}})
                recs = self._swe_cell(ep, bench, lang, tasks) if bench.kind == "resolved_rate" else self._cell(ep, bench, lang, tasks, tasks_by_id)
                norm = self._normalization(ep, b, l, bench, lang, tasks, recs, ref_vals, meta)
                cell, pt = build_cell(bench=bench, lang=lang, cfg=cfg, tasks=tasks, recs=recs, norm=norm)
                image = self.runner.image_for(lang)
                cell["environment"] = environment(lang, image, self.runner.digest(image), self.runner.tool_versions(lang), recs)
                cell["dataset"] = meta
                node["benchmarks"].setdefault(b, {"languages": {}})["languages"][l] = cell
                pt_node["benchmarks"].setdefault(b, {"languages": {}})["languages"][l] = {"tasks": pt}
        run_meta = {"id": cfg.run_id, "started_at": started, "finished_at": now(), "ceres_version": __version__,
                    "config": cfg.redacted()}
        json_reporter.write(self.out, cfg.run_id, run_meta, results, per_task)
        xlsx.append(self.out / "metrics.xlsx", cfg, run_meta, results)
        return results

    # ------------------------------------------------------------------ datasets
    def _dataset(self, bench, b, l):
        if (b, l) not in self._datasets:
            self._datasets[(b, l)] = bench.load(l, self.cfg.dataset_revisions.get(b), self.cfg.max_tasks)
        return self._datasets[(b, l)]

    # ------------------------------------------------------------------ stages 2-3 + 4-6
    def _generate(self, ep, bench, lang, tasks) -> dict[tuple[str, int], str | None]:
        provider = registry.providers.get(ep.type)(ep)
        dec = self.cfg.decoding
        dec_hash = stable_hash([dec, ep.mode, ep.extra_body])
        n = self.cfg.samples_per_task

        def one(arg):
            t, i = arg
            key = stable_hash([ep.id, ep.model, bench.id, lang.id, t.task_id, i, dec_hash])
            hit = self.cache.get("generations", key)
            if hit is not None and (hit.get("text") or "").strip():
                return (t.task_id, i), hit["text"]
            params = dict(dec)
            if "seed" in params and params["seed"] is not None:
                params["seed"] = int(params["seed"]) + i
            req = GenRequest(prompt=t.completion_prompt, messages=[{"role": "user", "content": t.chat_prompt}],
                             stop=list(dict.fromkeys(t.stop_tokens + lang.default_stop_tokens)), params=params)
            try:
                text = provider.generate(req)
            except RuntimeError as e:
                log.warning("generation failed for %s#%d: %s", t.task_id, i, e)
                return (t.task_id, i), None
            if text and text.strip():
                self.cache.put("generations", key, {"text": text})
            return (t.task_id, i), text if text and text.strip() else None

        work = [(t, i) for t in tasks for i in range(n)]
        log.info("  generate: %d requests (cached ones are free)", len(work))
        with ThreadPoolExecutor(ep.concurrency) as ex:
            return dict(ex.map(one, work))

    def _cell(self, ep, bench, lang, tasks, tasks_by_id) -> list[dict]:
        raw = self._generate(ep, bench, lang, tasks)
        items = []
        for t in tasks:
            for i in range(self.cfg.samples_per_task):
                text = raw[(t.task_id, i)]
                a = lang.assemble(t, text) if text is not None else {"program": None, "region": None, "error": "generation_failed"}
                items.append({"task_id": t.task_id, "sample_index": i, **a})
        return self.evaluator.process(lang, items, tasks_by_id)

    def _swe_cell(self, ep, bench, lang, tasks) -> list[dict]:
        """Patch-shaped benchmark: native resolved-rate through the official harness; I3 deltas are not computed."""
        raw = self._generate(ep, bench, lang, tasks)
        recs = []
        for i in range(self.cfg.samples_per_task):
            preds, empty = [], set()
            for t in tasks:
                text = raw[(t.task_id, i)]
                patch = lang.truncate(lang.extract_code(text), t.stop_tokens) if text else ""
                if patch.strip():
                    preds.append({"instance_id": t.task_id, "model_patch": patch})
                else:
                    empty.add(t.task_id)
            key = stable_hash(["swe", bench._dataset(lang.id), preds])
            hit = self.cache.get("swe", key)
            if hit is None:
                resolved = sorted(bench.evaluate_patches(lang.id, preds, f"{self.cfg.run_id}-{ep.id}-{i}"))
                hit = {"resolved": resolved}
                self.cache.put("swe", key, hit)
            for t in tasks:
                err = "empty_generation" if t.task_id in empty else None
                recs.append({"task_id": t.task_id, "sample_index": i, "status": "errored" if err else "ok", "error": err,
                             "correct": t.task_id in set(hit["resolved"]), "region": None, "exec": None, "measure": None,
                             "analysis": None})
        return recs

    # ------------------------------------------------------------------ normalization
    def _reference_values(self, bench, lang, tasks, tasks_by_id, meta):
        items = []
        for t in tasks:
            region = bench.reference_region(t, lang.id)
            if region is not None:
                items.append({"task_id": t.task_id, "sample_index": -1, **lang.assemble_reference(t, region)})
        log.info("  reference solutions: %d/%d tasks", len(items), len(tasks))
        recs = [r for r in self.evaluator.process(lang, items, tasks_by_id) if r["correct"]] if items else []
        image = self.runner.image_for(lang)
        rev = f"dataset:{meta['hash']}|refs:{bench.reference_revision(lang.id)}|image:{self.runner.digest(image)}"
        return {"task_refs": {r["task_id"]: reference_values([r], lang) for r in recs}, "revision": rev}

    def _baseline_data(self):
        if self._baseline is None:
            rid = self.cfg.baseline["run_id"]
            self._baseline = (json.loads((self.out / f"{rid}.summary.json").read_text()),
                              json.loads((self.out / f"{rid}.per_task.json").read_text()))
        return self._baseline

    def _normalization(self, ep, b, l, bench, lang, tasks, recs, ref_vals, meta) -> dict:
        mode = self.cfg.normalization
        if mode == "none" or bench.kind == "resolved_rate" and mode == "reference_solution":
            return {"mode": mode, "task_refs": {}, "cell_refs": {}, "revision": None}
        needed = [m for ms in required_metrics(lang.readability_metric).values() for m in ms]
        if mode == "reference_solution":
            with_correct = {r["task_id"] for r in recs if r["correct"]}
            return {"mode": mode, "task_refs": ref_vals["task_refs"], "revision": ref_vals["revision"],
                    "cell_refs": cell_reference(ref_vals["task_refs"], with_correct, needed)}
        # baseline_model
        summary, per_task = self._baseline_data()
        bid = self.cfg.baseline["endpoint_id"]
        try:
            cell = summary["results"][bid]["benchmarks"][b]["languages"][l]
            pt = per_task["results"][bid]["benchmarks"][b]["languages"][l]["tasks"]
        except KeyError:
            return {"mode": mode, "task_refs": {}, "cell_refs": {}, "revision": f"baseline:{self.cfg.baseline['run_id']}"}
        flat = {m: (st["correct"]["median"] if st else None) for g in cell["metric_groups"].values() if isinstance(g, dict)
                for m, st in g.items() if isinstance(st, dict) and "correct" in st}
        task_refs = {tid: {m: (st["correct"]["median"] if st else None)
                           for g in v["metric_groups"].values() if isinstance(g, dict)
                           for m, st in g.items() if isinstance(st, dict) and "correct" in st} for tid, v in pt.items()}
        return {"mode": mode, "task_refs": task_refs, "cell_refs": flat, "revision": f"baseline:{self.cfg.baseline['run_id']}"}


def build_images(root: Path, only: list[str] | None = None) -> None:
    for d in sorted((root / "docker").iterdir()):
        if d.is_dir() and (not only or d.name in only):
            subprocess.run(["docker", "build", "-t", f"ceres-{d.name}:latest", str(d)], check=True)
