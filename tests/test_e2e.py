"""End-to-end orchestration with a fake provider, a tiny benchmark, and a host-side stand-in for containers."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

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

    def reference_region(self, task, language):
        return "    return x + 1\n"


class LocalRunner(container.ContainerRunner):
    """Runs the real harness in a temp dir instead of docker (test only)."""
    def digest(self, image): return "sha256:test"
    def tool_versions(self, lang): return "local"

    def execute(self, lang, program, tests, repeats=1, cpuset=None):
        plan = lang.plan(program)
        with tempfile.TemporaryDirectory() as w, tempfile.TemporaryDirectory() as s:
            (Path(w) / plan.filename).write_text(program)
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
        "samples_per_task": 2, "repeats_per_solution": 3, "normalization": "reference_solution",
        "ceres_score": {"weights": {"efficiency": 1, "readability": 1, "style": 1}, "min_cohort_n": 1, "sub_score_cap": 1.25},
    })
    orchestrator.Orchestrator(cfg).run()
    summary = json.loads((tmp_path / "e2e.summary.json").read_text())
    cell = summary["results"]["fk"]["benchmarks"]["tiny"]["languages"]["python"]
    assert cell["counts"] == {"tasks": 3, "solutions": 6, "correct": 4, "incorrect": 2, "errored": 0}
    assert abs(cell["metric_groups"]["correctness"]["pass@1"] - 2 / 3) < 1e-9
    assert cell["metric_groups"]["efficiency"]["wall_time_ms"]["correct"]["n"] == 4
    assert cell["metric_groups"]["style"]["linter_score"]["correct"]["mean"] == 1
    assert cell["ceres_score"]["ceres_score"] is not None and cell["ceres_score"]["cohort"] == "correct"
    assert (tmp_path / "e2e.per_task.json").exists() and (tmp_path / "metrics.xlsx").exists()
    # resumable: second run is served from caches and reproduces the same verdicts
    orchestrator.Orchestrator(cfg).run()
    again = json.loads((tmp_path / "e2e.summary.json").read_text())
    assert again["results"]["fk"]["benchmarks"]["tiny"]["languages"]["python"]["counts"] == cell["counts"]
    assert "api_key" not in json.dumps(summary)
