from __future__ import annotations

import math
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from typing import Any

LANG_NAMES = {"python": "Python", "java": "Java", "rust": "Rust", "ruby": "Ruby", "racket": "Racket", "d": "D"}


@dataclass
class Task:
    """Plain, serializable task. Benchmarks never import language plugins."""
    task_id: str
    prefix: str                 # scaffolding placed before the generated region (e.g. signature + docstring)
    suffix: str                 # scaffolding after the generated region (e.g. tests)
    completion_prompt: str      # completion-shaped request
    chat_prompt: str            # instruction-shaped request
    stop_tokens: list[str] = field(default_factory=list)
    tests: list[dict[str, str]] | None = None   # stdin/stdout cases; None = exit code decides
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self):
        return asdict(self)


def pass_at_k(n: int, c: int, k: int) -> float:
    """Unbiased estimator (Chen et al. 2021). Requires n >= k."""
    if n - c < k:
        return 1.0
    return 1.0 - math.comb(n - c, k) / math.comb(n, k)


class Benchmark(ABC):
    id: str = ""
    languages: tuple[str, ...] = ()
    kind: str = "pass_at_k"  # or "resolved_rate"
    default_reference_kind: str = "none"  # "canonical" when gold solutions exist

    @classmethod
    def unsupported_reason(cls, language: str) -> str | None:
        if language in cls.languages:
            return None
        return f"benchmark '{cls.id}' declares no support for language '{language}' (supported: {list(cls.languages)})"

    @abstractmethod
    def load(self, language: str, revision: str | None = None, limit: int | None = None) -> tuple[list[Task], dict]:
        """Return (tasks, dataset_meta{revision, hash, ...})."""

    def reference_region(self, task: Task, language: str) -> str | None:
        """Canonical solution region (replacing the generated completion) or None."""
        return None

    def reference_revision(self, language: str) -> str:
        return "none"

    # --- correctness ---
    def correctness(self, per_task_correct: dict[str, list[bool]], ks: list[int]) -> dict[str, float | None]:
        out: dict[str, float | None] = {}
        for k in ks:
            vals = [pass_at_k(len(v), sum(v), k) for v in per_task_correct.values() if len(v) >= k]
            out[f"pass@{k}"] = sum(vals) / len(vals) if vals else None
        return out

    def task_correctness(self, flags: list[bool], ks: list[int]) -> dict[str, Any]:
        d: dict[str, Any] = {"any_passed": any(flags), "sample_pass": flags, "n": len(flags), "c": sum(flags)}
        for k in ks:
            if len(flags) >= k:
                d[f"pass@{k}"] = pass_at_k(len(flags), sum(flags), k)
        return d

    def headline(self, correctness: dict[str, float | None]) -> float | None:
        """C in ceres_score."""
        return correctness.get("pass@1")
