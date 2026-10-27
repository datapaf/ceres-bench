"""Python HumanEval / MBPP built from the original datasets (MultiPL-E has no Python config)."""
from __future__ import annotations

import ast
import re

from ..hf import resolve_dataset_revision
from ..util import stable_hash
from .base import LANG_NAMES, Task
from ._multipl_e import CHAT_TEMPLATE

PY_STOPS = ["\ndef ", "\nclass ", "\nif __name__", "\nprint(", "\n#", "\nassert "]


def _task(tid, prefix, suffix):
    return Task(tid, prefix, suffix, prefix, CHAT_TEMPLATE.format(lang=LANG_NAMES["python"], fence="python", prompt=prefix), list(PY_STOPS))


def _mbpp_target(fns: list[ast.FunctionDef], tests: list[str]) -> ast.FunctionDef | None:
    """Pick the function under test. Avoid naive `name in test` (matches 'a' inside 'assert')."""
    if not fns:
        return None
    blob = "\n".join(tests)
    for f in fns:
        if re.search(rf"\b{re.escape(f.name)}\s*\(", blob):
            return f
    return fns[-1]


def load_humaneval(revision, limit):
    from datasets import load_dataset
    revision = resolve_dataset_revision("openai/openai_humaneval", revision)
    ds = load_dataset("openai/openai_humaneval", split="test", revision=revision)
    tasks = []
    for r in ds:
        tid = f"HumanEval_{r['task_id'].split('/')[1]}"
        tasks.append(_task(tid, r["prompt"], f"\n{r['test']}\n\ncheck({r['entry_point']})\n"))
        if limit and len(tasks) >= limit:
            break
    return tasks, {"dataset": "openai/openai_humaneval", "revision": revision or "latest", "hash": stable_hash([t.to_dict() for t in tasks])}


def load_mbpp(revision, limit):
    from datasets import load_dataset
    revision = resolve_dataset_revision("google-research-datasets/mbpp", revision)
    ds = load_dataset("google-research-datasets/mbpp", "sanitized", split="test", revision=revision)
    tasks = []
    for r in ds:
        src, tests = r["code"], r["test_list"]
        mod = ast.parse(src)
        fns = [n for n in mod.body if isinstance(n, ast.FunctionDef)]
        target = _mbpp_target(fns, tests)
        if target is None:
            continue
        lines = src.splitlines()
        # Only the signature comes from the gold code; its helpers/imports would leak the solution.
        header = "\n".join(lines[target.lineno - 1:target.body[0].lineno - 1]).rstrip()
        prefix = "\n".join(r["test_imports"]) + ("\n" if r["test_imports"] else "")
        prefix += header + f'\n    """{r["prompt"].strip()}"""\n'
        tid = f"mbpp_{r['task_id']}_{target.name}"
        tasks.append(_task(tid, prefix, "\n" + "\n".join(tests) + "\n"))
        if limit and len(tasks) >= limit:
            break
    return tasks, {"dataset": "mbpp:sanitized", "revision": revision or "latest", "hash": stable_hash([t.to_dict() for t in tasks])}
