"""LiveCodeBench adapted to every CERES language through a language-agnostic stdin/stdout harness.

Loads release snapshots from the published ``test*.jsonl`` files (no Hugging Face loading script;
``datasets`` 5.x rejects script-based dataset repos).
"""
from __future__ import annotations

import base64
import json
import pickle  # noqa: S403 - LiveCodeBench private tests are distributed as zlib+pickle
import zlib

from ..hf import resolve_dataset_revision
from ..registry import benchmarks
from ..util import stable_hash
from .base import LANG_NAMES, Benchmark, Task

MAX_TESTS = 30
REPO = "livecodebench/code_generation_lite"
DEFAULT_RELEASE = "release_v5"
RELEASE_JSONL = {
    "release_v1": "test.jsonl",
    "release_v2": "test2.jsonl",
    "release_v3": "test3.jsonl",
    "release_v4": "test4.jsonl",
    "release_v5": "test5.jsonl",
    "release_v6": "test6.jsonl",
}

CHAT = (
    "Solve the following competitive programming problem in {lang}. "
    "Write a complete program that reads from standard input and writes to standard output. "
    "{hint}Reply with ONLY the program inside a single fenced code block.\n\n{question}"
)
HINTS = {
    "java": "The public entry class must be named `Main`. ",
    "rust": "Use only the standard library. ",
    "go": "Use only the standard library. Write a `package main` program with `func main()`. ",
}


def _decode_private(blob: str) -> list[dict]:
    try:
        return json.loads(pickle.loads(zlib.decompress(base64.b64decode(blob.encode()))))  # noqa: S301
    except Exception:
        return []


def _iter_rows(release: str, revision: str | None):
    from huggingface_hub import hf_hub_download
    fname = RELEASE_JSONL[release]
    path = hf_hub_download(REPO, fname, repo_type="dataset", revision=revision)
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                yield json.loads(line)


@benchmarks.register("livecodebench")
class LiveCodeBench(Benchmark):
    id = "livecodebench"
    languages = ("python", "java", "go", "rust", "ruby", "racket", "d")

    def load(self, language, revision=None, limit=None, release: str = DEFAULT_RELEASE):
        rev = resolve_dataset_revision(REPO, revision)
        lang, fence = LANG_NAMES[language], language
        tasks: list[Task] = []
        skipped = 0
        for row in _iter_rows(release, rev):
            if row.get("starter_code"):
                skipped += 1
                continue
            cases = json.loads(row["public_test_cases"]) + _decode_private(row["private_test_cases"])
            cases = [c for c in cases if c.get("testtype") == "stdin"][:MAX_TESTS]
            if not cases:
                skipped += 1
                continue
            q = row["question_content"]
            tasks.append(Task(
                task_id=str(row["question_id"]), prefix="", suffix="",
                completion_prompt=f"{q}\n\nA complete {lang} program that reads stdin and writes stdout:\n```{fence}\n",
                chat_prompt=CHAT.format(lang=lang, hint=HINTS.get(language, ""), question=q),
                stop_tokens=["```"],
                tests=[{"stdin": c["input"], "expected": c["output"]} for c in cases],
            ))
            if limit and len(tasks) >= limit:
                break
        meta = {"dataset": f"{REPO}:{release}", "revision": rev or "cached", "jsonl": RELEASE_JSONL[release],
                "hash": stable_hash([t.to_dict() for t in tasks]), "skipped_functional": skipped}
        return tasks, meta
