"""End-to-end orchestration with a fake provider, a tiny benchmark, and a host-side stand-in for containers."""
import json
import math
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from ceres import config, orchestrator, registry
from ceres.benchmarks.base import Benchmark, Task
from ceres.providers.base import Provider
from ceres.runner import container

HARNESS = Path(container.__file__).parent / "assets" / "harness.py"


@registry.providers.register("fake")
class Fake(Provider):
    def generate(self, req):
        return "```python\n    return x + 1\n```" if "inc" in req.prompt else "```python\n    return 0\n```"


@registry.benchmarks.register("tiny")
class Tiny(Benchmark):
    id, languages = "tiny", ("python",)

    def load(self, language, revision=None, limit=None):
        mk = lambda n: Task(n, f"def {n}(x):\n", f"\n\nassert {n}(1) == 2\n", f"def {n}(x):\n", "inc " + n, ["\ndef "])  # noqa: E731
        return [mk("inc_a"), mk("inc_b"), mk("zero_c")], {"revision": "r", "hash": "h"}


class LocalRunner(container.ContainerRunner):
    """Runs the real harness in a temp dir instead of docker (test only)."""
    def digest(self, image): return "sha256:test"
    def tool_versions(self, lang): return "local"

    def execute(self, lang, program, tests, repeats=1, cpuset=None, files=None, copies=None):
        plan = lang.plan(program)
        with tempfile.TemporaryDirectory() as w, tempfile.TemporaryDirectory() as s:
            (Path(w) / plan.filename).write_text(program)
            for n, t in (files or {}).items():
                (Path(w) / n).write_text(t)
            for n, src in (copies or {}).items():
                (Path(w) / n).write_text(Path(src).read_text())
            spec = {"build": plan.build, "run": plan.run, "tests": tests, "repeats": repeats, "timeout": 10, "output_limit": 10000}
            (Path(w) / "spec.json").write_text(json.dumps(spec))
            env = {**os.environ, "CERES_SCRATCH": s, "CERES_WORKDIR": w}
            return json.loads(subprocess.run([sys.executable, str(HARNESS), f"{w}/spec.json"], env=env, capture_output=True, text=True).stdout)

    def analyze(self, lang, source):
        return {"versions": {"linter": "fake 1", "readability_analyzer": "fake 1"},
                "functions": [{"name": "f", "start": 1, "end": 99, "cc": 2}], "lint": [{"line": 2, "rule": "X"}]}


def test_full_run(tmp_path, monkeypatch):
    monkeypatch.setattr(orchestrator, "ContainerRunner", LocalRunner)
    cfg = config.parse({
        "run_id": "e2e", "results_dir": str(tmp_path), "benchmarks": ["tiny"], "languages": ["python"],
        "endpoints": [{"id": "fk", "type": "fake", "model": "fake-1", "mode": "chat"}],
        "samples_per_task": 2, "repeats_per_solution": 3, "normalization": "none",
        "ceres_score": {"weights": {"efficiency": 1, "readability": 1, "style": 1}, "min_cohort_n": 1, "sub_score_cap": 1.25},
    })
    orchestrator.Orchestrator(cfg).run()
    summary = json.loads((tmp_path / "e2e.summary.json").read_text())
    cell = summary["results"]["fk"]["benchmarks"]["tiny"]["languages"]["python"]
    assert cell["counts"] == {"tasks": 3, "solutions": 6, "correct": 4, "incorrect": 2, "errored": 0}
    assert abs(cell["metric_groups"]["correctness"]["pass@1"] - 2 / 3) < 1e-9
    assert cell["metric_groups"]["efficiency"]["wall_time_ms"]["correct"]["n"] == 4
    assert cell["metric_groups"]["style"]["linter_score"]["correct"]["mean"] == 1
    assert cell["metric_groups"]["efficiency"]["cpu_time_ms"]["correct"]["n"] == 4
    assert cell["ceres_score"]["reason"] == "normalization_disabled"
    assert (tmp_path / "e2e.per_task.json").exists() and (tmp_path / "metrics.xlsx").exists()
    sols = list((tmp_path / "e2e.solutions.jsonl").read_text().strip().splitlines())
    assert len(sols) == 6

    cfg3 = config.parse({**cfg.raw, "run_id": "e2e-reagg", "ceres_score": {**cfg.raw["ceres_score"], "sub_score_cap": 1.5}})
    orchestrator.Orchestrator(cfg3).reaggregate(tmp_path / "e2e.solutions.jsonl")
    sc2 = json.loads((tmp_path / "e2e-reagg.summary.json").read_text())["results"]["fk"]["benchmarks"]["tiny"]["languages"]["python"]
    assert sc2["counts"] == cell["counts"]

    # a second run normalized by the first: same model and same solutions -> every ratio is 1
    cfg2 = config.parse({**cfg.raw, "run_id": "e2e-b", "normalization": "baseline_model",
                         "baseline": {"run_id": "e2e", "endpoint_id": "fk"}})
    orchestrator.Orchestrator(cfg2).run()
    sc = json.loads((tmp_path / "e2e-b.summary.json").read_text())["results"]["fk"]["benchmarks"]["tiny"]["languages"]["python"]["ceres_score"]
    assert sc["n_tasks_paired"]["cognitive_complexity"] == 2
    r = sc["ratios"]
    assert r["cognitive_complexity"] == r["violations_per_100_loc"] == 1.0
    assert r["cpu_time_ms"] == pytest.approx(1.0, rel=0.5)          # re-measured: timing noise only
    assert sc["Q"] == pytest.approx(1.0, rel=0.2) and sc["C"] == pytest.approx(2 / 3)
    # resumable: second run is served from caches and reproduces the same verdicts
    orchestrator.Orchestrator(cfg).run()
    again = json.loads((tmp_path / "e2e.summary.json").read_text())
    assert again["results"]["fk"]["benchmarks"]["tiny"]["languages"]["python"]["counts"] == cell["counts"]
    assert "api_key" not in json.dumps(summary)

    cfg3 = config.parse({**cfg.raw, "run_id": "e2e-c", "normalization": "absolute"})
    orchestrator.Orchestrator(cfg3).run()
    sc = json.loads((tmp_path / "e2e-c.summary.json").read_text())["results"]["fk"]["benchmarks"]["tiny"]["languages"]["python"]["ceres_score"]
    assert sc["normalization"] == "absolute" and sc["ceres_score"] >= -math.log(2 / 3) - 1e-9
    assert sc["penalty_correctness"] == pytest.approx(-math.log(2 / 3))
    assert sc["penalty_correctness"] + sc["penalty_quality"] == pytest.approx(sc["ceres_score"])


def test_run_from_generations_file(tmp_path, monkeypatch):
    monkeypatch.setattr(orchestrator, "ContainerRunner", LocalRunner)
    raw = {"run_id": "src", "results_dir": str(tmp_path), "benchmarks": ["tiny"], "languages": ["python"],
           "endpoints": [{"id": "fk", "type": "fake", "model": "fake-1", "mode": "chat"}],
           "samples_per_task": 2, "repeats_per_solution": 3, "normalization": "none"}
    orchestrator.Orchestrator(config.parse(raw)).run()
    gens = tmp_path / "src.generations.jsonl"
    rows = [json.loads(l) for l in gens.read_text().splitlines()]
    assert len(rows) == 6 and {r["task_id"] for r in rows} == {"inc_a", "inc_b", "zero_c"}

    # re-evaluate offline: the provider must not be called; drop one sample and make another correct
    monkeypatch.setattr(Fake, "generate", lambda self, req: (_ for _ in ()).throw(AssertionError("API called")))
    rows = [r for r in rows if not (r["task_id"] == "inc_b" and r["sample_index"] == 1)]
    for r in rows:
        if r["task_id"] == "zero_c":
            r.pop("endpoint")                                  # endpoint-less record applies to every endpoint
            r["text"] = "```python\n    return x + 1\n```"
    custom = tmp_path / "custom.jsonl"
    custom.write_text("".join(json.dumps(r) + "\n" for r in rows))
    orchestrator.Orchestrator(config.parse({**raw, "run_id": "re"}), custom).run()
    cell = json.loads((tmp_path / "re.summary.json").read_text())["results"]["fk"]["benchmarks"]["tiny"]["languages"]["python"]
    assert cell["counts"]["correct"] == 5 and cell["counts"]["errored"] == 1
