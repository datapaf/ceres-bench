"""Python HumanEval / MBPP built from the original datasets (MultiPL-E has no Python config)."""
from __future__ import annotations

import ast

from ..hf import resolve_dataset_revision
from ..util import stable_hash
from .base import LANG_NAMES, Task
from ._multipl_e import CHAT_TEMPLATE

PY_STOPS = ["\ndef ", "\nclass ", "\nif __name__", "\nprint(", "\n#", "\nassert "]


def _task(tid, prefix, suffix):
    return Task(tid, prefix, suffix, prefix, CHAT_TEMPLATE.format(lang=LANG_NAMES["python"], fence="python", prompt=prefix), list(PY_STOPS))


def load_humaneval(revision, limit):
    from datasets import load_dataset
    revision = resolve_dataset_revision("openai/openai_humaneval", revision)
    ds = load_dataset("openai/openai_humaneval", split="test", revision=revision)
    tasks, refs = [], {}
    for r in ds:
        tid = f"HumanEval_{r['task_id'].split('/')[1]}"
        tasks.append(_task(tid, r["prompt"], f"\n{r['test']}\n\ncheck({r['entry_point']})\n"))
        refs[tid] = r["canonical_solution"]
        if limit and len(tasks) >= limit:
            break
    return tasks, refs, {"dataset": "openai/openai_humaneval", "revision": revision or "latest", "hash": stable_hash([t.to_dict() for t in tasks])}


def load_mbpp(revision, limit):
    from datasets import load_dataset
    revision = resolve_dataset_revision("google-research-datasets/mbpp", revision)
    ds = load_dataset("google-research-datasets/mbpp", "sanitized", split="test", revision=revision)
    tasks, refs = [], {}
    for r in ds:
        src, tests = r["code"], r["test_list"]
        mod = ast.parse(src)
        fns = [n for n in mod.body if isinstance(n, ast.FunctionDef)]
        target = next((f for f in fns if f.name in tests[0]), fns[-1] if fns else None)
        if target is None:
            continue
        lines = src.splitlines()
        body0 = target.body[0].lineno - 1
        if ast.get_docstring(target) is not None and len(target.body) > 1:
            body0 = target.body[1].lineno - 1
        header = "\n".join(lines[target.lineno - 1:target.body[0].lineno - 1]).rstrip()
        helpers = "\n".join(lines[:target.lineno - 1]).strip()
        prefix = "\n".join(r["test_imports"]) + ("\n" if r["test_imports"] else "")
        prefix += (helpers + "\n\n" if helpers else "") + header + f'\n    """{r["prompt"].strip()}"""\n'
        tid = f"mbpp_{r['task_id']}_{target.name}"
        tasks.append(_task(tid, prefix, "\n" + "\n".join(tests) + "\n"))
        refs[tid] = "\n".join(lines[body0:target.end_lineno]) + "\n"
        if limit and len(tasks) >= limit:
            break
    return tasks, refs, {"dataset": "mbpp:sanitized", "revision": revision or "latest", "hash": stable_hash([t.to_dict() for t in tasks])}
