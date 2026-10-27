"""Shared MultiPL-E loader used by HumanEval and MBPP (multilingual)."""
from __future__ import annotations

from ..hf import resolve_dataset_revision
from ..util import stable_hash
from .base import LANG_NAMES, Benchmark, Task

MULTIPLE_CODES = {"python": "py", "java": "java", "go": "go", "rust": "rs", "ruby": "rb", "racket": "rkt", "d": "d"}

CHAT_TEMPLATE = (
    "Complete the following {lang} code. The code below stops in the middle of a function. "
    "Reply with ONLY the code that continues it, inside a single fenced code block. "
    "Do not repeat the given code, do not add tests or a main entry point.\n\n```{fence}\n{prompt}```"
)


class MultiPLEBenchmark(Benchmark):
    dataset_prefix = ""  # "humaneval" | "mbpp"
    languages = tuple(MULTIPLE_CODES)

    def load(self, language, revision=None, limit=None):
        try:
            from datasets import load_dataset
        except ImportError as e:  # pragma: no cover
            raise RuntimeError("install the 'datasets' extra: pip install 'ceres-bench[datasets]'") from e
        rev = resolve_dataset_revision("nuprl/MultiPL-E", revision)
        name = f"{self.dataset_prefix}-{MULTIPLE_CODES[language]}"
        ds = load_dataset("nuprl/MultiPL-E", name, split="test", revision=rev)
        tasks: list[Task] = []
        for row in ds:
            prompt = row["prompt"]
            tasks.append(Task(
                task_id=row["name"],
                prefix=prompt,
                suffix="\n" + row["tests"],
                completion_prompt=prompt,
                chat_prompt=CHAT_TEMPLATE.format(lang=LANG_NAMES[language], fence=language, prompt=prompt),
                stop_tokens=list(row["stop_tokens"]),
            ))
            if limit and len(tasks) >= limit:
                break
        meta = {"dataset": f"nuprl/MultiPL-E:{name}", "revision": rev, "hash": stable_hash([t.to_dict() for t in tasks])}
        return tasks, meta
