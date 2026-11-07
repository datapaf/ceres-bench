"""Orchestrator: resolve -> generate -> assemble -> execute -> measure -> analyze -> aggregate -> report."""
from __future__ import annotations

import datetime as dt
import json
import logging
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import __version__, registry
from .aggregate import build_cell, environment
from .benchmarks.base import Task
from .config import Config, validate_matrix
from .pipeline import Evaluator
from .providers.base import GenRequest
from .reporters import json_reporter, xlsx
from .runner.container import ContainerRunner
from .solutions import export_solution, load_solutions, group_solutions, write_solutions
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


def load_generations(path: Path) -> dict[tuple, str]:
    """JSONL, one generation per line: {"benchmark", "language", "task_id", "sample_index", "text"}
    plus optional "endpoint" (an endpoint id from the config; omitted = applies to every endpoint)."""
    out: dict[tuple, str] = {}
    for n, line in enumerate(Path(path).read_text().splitlines(), 1):
        if not line.strip():
            continue
        try:
            r = json.loads(line)
            key = (r.get("endpoint"), r["benchmark"], r["language"], str(r["task_id"]), int(r.get("sample_index", 0)))
            text = r["text"]
        except (ValueError, KeyError, TypeError) as e:
            raise ValueError(f"{path}:{n}: bad generation record ({e})") from None
        if key in out:
            raise ValueError(f"{path}:{n}: duplicate generation for {key}")
        out[key] = text
    return out


class Orchestrator:
    def __init__(self, cfg: Config, generations: Path | None = None):
        self.cfg = cfg
        self.imported = load_generations(generations) if generations else None
        self._produced: list[dict] = []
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
        solution_rows: list[dict] = []
        for b, l in pairs:
            bench = registry.benchmarks.get(b)()
            lang = registry.languages.get(l)()
            log.info("== %s / %s", b, l)
            tasks, meta = self._dataset(bench, b, l)
            tasks_by_id = {t.task_id: t for t in tasks}
            for ep in cfg.endpoints:
                log.info("-- endpoint %s", ep.id)
                node = results.setdefault(ep.id, {"endpoint": {"type": ep.type, "model": ep.model, "base_url": ep.base_url,
                                                               "mode": ep.mode}, "benchmarks": {}})
                pt_node = per_task.setdefault(ep.id, {"endpoint": node["endpoint"], "benchmarks": {}})
                recs = self._swe_cell(ep, bench, lang, tasks) if bench.kind == "resolved_rate" else self._cell(ep, bench, lang, tasks, tasks_by_id)
                for r in recs:
                    solution_rows.append({"endpoint": ep.id, "benchmark": b, "language": l, **export_solution(r)})
                norm = self._normalization(b, l, bench)
                cell, pt = build_cell(bench=bench, lang=lang, cfg=cfg, tasks=tasks, recs=recs, norm=norm)
                image = self.runner.image_for(lang)
                cell["environment"] = environment(lang, image, self.runner.digest(image), self.runner.tool_versions(lang), recs)
                cell["dataset"] = meta
                node["benchmarks"].setdefault(b, {"languages": {}})["languages"][l] = cell
                pt_node["benchmarks"].setdefault(b, {"languages": {}})["languages"][l] = {"tasks": pt}
        run_meta = {"id": cfg.run_id, "started_at": started, "finished_at": now(), "ceres_version": __version__,
                    "config": cfg.redacted()}
        if self.imported is not None:
            run_meta["generations_source"] = "file"
        json_reporter.write(self.out, cfg.run_id, run_meta, results, per_task)
        write_solutions(self.out / f"{cfg.run_id}.solutions.jsonl", solution_rows)
        with (self.out / f"{cfg.run_id}.generations.jsonl").open("w") as f:
            for r in self._produced:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        xlsx.append(self.out / "metrics.xlsx", cfg, run_meta, results)
        return results

    def reaggregate(self, solutions_path: Path | None = None) -> dict:
        """Rebuild summary/per_task from `<run_id>.solutions.jsonl` (no generation or container runs)."""
        cfg = self.cfg
        path = solutions_path or (self.out / f"{cfg.run_id}.solutions.jsonl")
        if not path.is_file():
            raise FileNotFoundError(f"solutions file not found: {path}")
        by_cell = group_solutions(load_solutions(path))
        pairs = validate_matrix(cfg)
        started = now()
        results: dict = {}
        per_task: dict = {}
        for b, l in pairs:
            bench = registry.benchmarks.get(b)()
            lang = registry.languages.get(l)()
            log.info("== %s / %s (reaggregate)", b, l)
            tasks, meta = self._dataset(bench, b, l)
            for ep in cfg.endpoints:
                log.info("-- endpoint %s", ep.id)
                recs = by_cell.get((ep.id, b, l), [])
                if len(recs) != len(tasks) * cfg.samples_per_task:
                    log.warning("  solutions %d, expected %d for this cell",
                                len(recs), len(tasks) * cfg.samples_per_task)
                node = results.setdefault(ep.id, {"endpoint": {"type": ep.type, "model": ep.model, "base_url": ep.base_url,
                                                               "mode": ep.mode}, "benchmarks": {}})
                pt_node = per_task.setdefault(ep.id, {"endpoint": node["endpoint"], "benchmarks": {}})
                norm = self._normalization(b, l, bench)
                cell, pt = build_cell(bench=bench, lang=lang, cfg=cfg, tasks=tasks, recs=recs, norm=norm)
                image = self.runner.image_for(lang)
                cell["environment"] = environment(lang, image, self.runner.digest(image), self.runner.tool_versions(lang), recs)
                cell["dataset"] = meta
                node["benchmarks"].setdefault(b, {"languages": {}})["languages"][l] = cell
                pt_node["benchmarks"].setdefault(b, {"languages": {}})["languages"][l] = {"tasks": pt}
        run_meta = {"id": cfg.run_id, "started_at": started, "finished_at": now(), "ceres_version": __version__,
                    "config": cfg.redacted(), "reaggregated_from": str(path)}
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
        out = self._generate_texts(ep, bench, lang, tasks)
        self._produced += [{"endpoint": ep.id, "model": ep.model, "benchmark": bench.id, "language": lang.id,
                            "task_id": tid, "sample_index": i, "text": text}
                           for (tid, i), text in out.items() if text is not None]
        return out

    def _imported(self, ep, bench, lang, tasks) -> dict[tuple[str, int], str | None]:
        n, out, missing = self.cfg.samples_per_task, {}, 0
        for t in tasks:
            for i in range(n):
                text = self.imported.get((ep.id, bench.id, lang.id, t.task_id, i),
                                         self.imported.get((None, bench.id, lang.id, t.task_id, i)))
                out[(t.task_id, i)] = text if text and text.strip() else None
                missing += out[(t.task_id, i)] is None
        log.info("  generations from file: %d/%d present", len(out) - missing, len(out))
        if missing:
            log.warning("  %d samples have no (or an empty) generation in the file; they count as generation_failed", missing)
        return out

    def _gen_key(self, ep, bench, lang, t, i, dec_hash) -> str:
        # Include prompts/stops so dataset or template changes invalidate the generation cache.
        return stable_hash([ep.id, ep.model, bench.id, lang.id, t.task_id, i, dec_hash,
                            t.completion_prompt, t.chat_prompt, t.stop_tokens, lang.default_stop_tokens])

    def _generate_texts(self, ep, bench, lang, tasks) -> dict[tuple[str, int], str | None]:
        if self.imported is not None:
            return self._imported(ep, bench, lang, tasks)
        provider = registry.providers.get(ep.type)(ep)
        dec = self.cfg.decoding
        dec_hash = stable_hash([dec, ep.mode, ep.extra_body])
        n = self.cfg.samples_per_task
        work = [(t, i) for t in tasks for i in range(n)]
        log.info("  generate: %d requests (cached ones are free)%s",
                 len(work), " [batch]" if provider.supports_batch() else "")

        if provider.supports_batch():
            return self._generate_batch(provider, ep, bench, lang, work, dec, dec_hash)

        def one(arg):
            t, i = arg
            key = self._gen_key(ep, bench, lang, t, i, dec_hash)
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

        with ThreadPoolExecutor(ep.concurrency) as ex:
            return dict(ex.map(one, work))

    def _generate_batch(self, provider, ep, bench, lang, work, dec, dec_hash) -> dict[tuple[str, int], str | None]:
        """Serve cache hits; submit/resume one OpenAI Batch for the misses."""
        out: dict[tuple[str, int], str | None] = {}
        pending: list[tuple[str, GenRequest, tuple[str, int]]] = []  # custom_id, req, (task_id, i)
        for t, i in work:
            key = self._gen_key(ep, bench, lang, t, i, dec_hash)
            hit = self.cache.get("generations", key)
            if hit is not None and (hit.get("text") or "").strip():
                out[(t.task_id, i)] = hit["text"]
                continue
            params = dict(dec)
            if "seed" in params and params["seed"] is not None:
                params["seed"] = int(params["seed"]) + i
            req = GenRequest(prompt=t.completion_prompt, messages=[{"role": "user", "content": t.chat_prompt}],
                             stop=list(dict.fromkeys(t.stop_tokens + lang.default_stop_tokens)), params=params)
            pending.append((key, req, (t.task_id, i)))

        if not pending:
            return out

        job_key = stable_hash([ep.id, ep.model, bench.id, lang.id, dec_hash, sorted(cid for cid, _, _ in pending)])
        state = self.cache.get("batches", job_key) or {}
        log.info("  batch: %d uncached / %d total%s",
                 len(pending), len(work),
                 f" (resuming {state.get('batch_id')})" if state.get("batch_id") else "")
        def persist(s: dict) -> None:
            self.cache.put("batches", job_key, s)

        try:
            results, state = provider.generate_batch(
                [(cid, req) for cid, req, _ in pending], state=state, on_state=persist)
        except RuntimeError as e:
            log.warning("batch generation failed: %s", e)
            if state.get("batch_id"):
                persist(state)
            for _, _, ti in pending:
                out[ti] = None
            return out

        persist(state)
        for cid, _req, ti in pending:
            text = results.get(cid)
            if text and text.strip():
                self.cache.put("generations", cid, {"text": text})
                out[ti] = text
            else:
                out[ti] = None
        return out

    def _cell(self, ep, bench, lang, tasks, tasks_by_id) -> list[dict]:
        raw = self._generate(ep, bench, lang, tasks)
        items = []
        for t in tasks:
            for i in range(self.cfg.samples_per_task):
                text = raw[(t.task_id, i)]
                a = lang.assemble(t, text, ep.mode) if text is not None else {"program": None, "region": None, "error": "generation_failed"}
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
                patch = lang.truncate(lang.extract(text, ep.mode, tags=("diff", "patch")), t.stop_tokens) if text else ""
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
    def _baseline_data(self):
        if self._baseline is None:
            rid = self.cfg.baseline["run_id"]
            self._baseline = (json.loads((self.out / f"{rid}.summary.json").read_text()),
                              json.loads((self.out / f"{rid}.per_task.json").read_text()))
        return self._baseline

    def _normalization(self, b, l, bench) -> dict:
        mode = self.cfg.normalization
        # SWE has no I3 efficiency/readability/style measurements; skip normalizer inputs entirely.
        if mode in ("none", "absolute") or bench.kind == "resolved_rate":
            return {"mode": mode, "task_refs": {}, "revision": None}
        # baseline_model: per-task correct-cohort medians of another model's run
        _, per_task = self._baseline_data()
        bid = self.cfg.baseline["endpoint_id"]
        rev = f"baseline:{self.cfg.baseline['run_id']}/{bid}"
        try:
            pt = per_task["results"][bid]["benchmarks"][b]["languages"][l]["tasks"]
        except KeyError:
            log.warning("baseline %s has no %s/%s cell; ceres_score will be null", rev, b, l)
            return {"mode": mode, "task_refs": {}, "revision": rev}
        task_refs = {tid: {m: (st["correct"]["median"] if st else None)
                           for g in v["metric_groups"].values() if isinstance(g, dict)
                           for m, st in g.items() if isinstance(st, dict) and "correct" in st}
                     for tid, v in pt.items() if v["correctness"].get("c")}
        return {"mode": mode, "task_refs": task_refs, "revision": rev}


def build_images(root: Path, only: list[str] | None = None) -> None:
    for d in sorted((root / "docker").iterdir()):
        if d.is_dir() and (not only or d.name in only):
            subprocess.run(["docker", "build", "-t", f"ceres-{d.name}:latest", str(d)], check=True)
