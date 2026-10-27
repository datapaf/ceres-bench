"""SWE-bench (original for Python, Multilingual for Java/Go/Rust/Ruby).

Evaluation delegates to the official ``swebench`` harness, which applies the patch and runs
FAIL_TO_PASS / PASS_TO_PASS inside the benchmark's own per-repository Docker images (the
documented exception to the lightweight-image rule). The host only orchestrates.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

from ..hf import resolve_dataset_revision
from ..registry import benchmarks
from ..util import stable_hash
from .base import Benchmark, Task

MULTILINGUAL_REPO_LANG = {
    "google/gson": "java", "apache/druid": "java", "javaparser/javaparser": "java",
    "projectlombok/lombok": "java", "apache/lucene": "java", "reactivex/rxjava": "java",
    "caddyserver/caddy": "go", "gin-gonic/gin": "go", "gohugoio/hugo": "go",
    "hashicorp/terraform": "go", "prometheus/prometheus": "go",
    "tokio-rs/tokio": "rust", "uutils/coreutils": "rust", "nushell/nushell": "rust",
    "tokio-rs/axum": "rust", "burntsushi/ripgrep": "rust", "sharkdp/bat": "rust", "astral-sh/ruff": "rust",
    "jekyll/jekyll": "ruby", "fluent/fluentd": "ruby", "fastlane/fastlane": "ruby",
    "jordansissel/fpm": "ruby", "faker-ruby/faker": "ruby", "rubocop/rubocop": "ruby",
}

PROMPT = (
    "You are a software engineer fixing a bug in the repository `{repo}` (base commit {commit}).\n"
    "Produce a patch in unified diff format (git apply compatible) that resolves the issue below. "
    "Reply with ONLY the diff inside a single ```diff fenced block.\n\n<issue>\n{issue}\n</issue>"
)


@benchmarks.register("swebench")
class SWEBench(Benchmark):
    id = "swebench"
    kind = "resolved_rate"
    languages = ("python", "java", "go", "rust", "ruby")

    @classmethod
    def unsupported_reason(cls, language):
        if language in ("racket", "d"):
            return f"no multilingual SWE-bench tasks exist for {language.capitalize() if language != 'd' else 'D'}"
        return super().unsupported_reason(language)

    def _dataset(self, language):
        return "SWE-bench/SWE-bench_Verified" if language == "python" else "SWE-bench/SWE-bench_Multilingual"

    def load(self, language, revision=None, limit=None):
        from datasets import load_dataset
        name = self._dataset(language)
        rev = resolve_dataset_revision(name, revision)
        tasks: list[Task] = []
        for row in load_dataset(name, split="test", revision=rev):
            if language != "python" and MULTILINGUAL_REPO_LANG.get(row["repo"].lower()) != language:
                continue
            p = PROMPT.format(repo=row["repo"], commit=row["base_commit"], issue=row["problem_statement"])
            tasks.append(Task(task_id=row["instance_id"], prefix="", suffix="", completion_prompt=p + "\n```diff\n",
                              chat_prompt=p, stop_tokens=["```"], extra={"repo": row["repo"]}))
            if limit and len(tasks) >= limit:
                break
        return tasks, {"dataset": name, "revision": rev, "hash": stable_hash([t.to_dict() for t in tasks])}

    def headline(self, correctness):
        return correctness.get("resolved_rate")

    def correctness(self, per_task_correct, ks):
        # Per-instance resolve rate: an instance counts if *any* sample resolves it.
        # Averaging over samples would understate resolve rate when samples_per_task > 1.
        vals = [any(v) for v in per_task_correct.values()]
        rate = sum(vals) / len(vals) if vals else None
        return {"resolved_rate": rate, "pct_resolved": (100.0 * rate) if rate is not None else None}

    def task_correctness(self, flags, ks):
        return {"any_passed": any(flags), "sample_pass": flags, "n": len(flags), "c": sum(flags),
                "resolved": any(flags)}

    def evaluate_patches(self, language: str, preds: list[dict], run_id: str, workers: int = 4) -> set[str]:
        """preds: [{instance_id, model_patch}] -> set of resolved instance ids."""
        if not preds:
            return set()
        with tempfile.TemporaryDirectory() as td:
            pp = Path(td) / "preds.jsonl"
            pp.write_text("\n".join(json.dumps({**p, "model_name_or_path": "ceres"}) for p in preds), encoding="utf-8")
            subprocess.run([sys.executable, "-m", "swebench.harness.run_evaluation",
                            "--dataset_name", self._dataset(language), "--predictions_path", str(pp),
                            "--max_workers", str(workers), "--run_id", run_id], check=True, cwd=td)
            report = Path(td) / f"ceres.{run_id}.json"
            if not report.exists():
                raise RuntimeError("swebench harness did not produce a report")
            return set(json.loads(report.read_text())["resolved_ids"])
