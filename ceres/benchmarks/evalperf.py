"""EvalPerf (EvalPlus): efficiency on performance-exercising inputs for HumanEval+ / MBPP+ tasks.

Python is described below. Go, D and Racket reuse the MultiPL-E task of the same HumanEval/MBPP index
(prompt and tests) and add a driver that calls the function on the same input (_evalperf_drivers).

Correctness comes from the EvalPlus `+` tests; efficiency is measured on the task's EvalPerf input
only. Both live in side files staged next to the program, so the source stays small for analysis:
  - ceres_check.py  (correctness run, `files`): the EvalPlus test code, executed against the entry point
  - pe_input.json   (measure runs, `measure_files`: host path, up to ~33 MB): the entry point's argument lists
The start-up baseline loads the same input without calling the solution, so cpu_time_ms and
extra_rss_mb are the solution's own cost.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path

from ..hf import resolve_dataset_revision
from ..registry import benchmarks
from ..util import stable_hash
from . import _evalperf_drivers as drivers
from . import _evalplus_cases as plus_cases
from ._multipl_e import CHAT_TEMPLATE
from ._python_native import PY_STOPS
from .base import LANG_NAMES, Benchmark, Task

REPO = "evalplus/evalperf"
PLUS = {"HumanEval": "evalplus/humanevalplus", "Mbpp": "evalplus/mbppplus"}
CACHE = Path(os.environ.get("CERES_EVALPERF_CACHE", Path.home() / ".cache" / "ceres" / "evalperf"))

CHAT = (
    "Complete the following Python code with an efficient implementation: it will be timed on large inputs. "
    "Reply with ONLY the code inside a single fenced code block. "
    "Do not add tests or a main entry point.\n\n```python\n{prompt}```"
)

SUFFIX = '''

if __name__ == "__main__":
    import os as _ceres_os
    if _ceres_os.path.exists("pe_input.json"):
        import json as _ceres_json
        with open("pe_input.json") as _ceres_f:
            _ceres_args = _ceres_json.load(_ceres_f)
        for _ceres_a in _ceres_args:
            {entry}(*_ceres_a)
    else:
        with open("ceres_check.py") as _ceres_f:
            exec(compile(_ceres_f.read(), "ceres_check.py", "exec"), {{"__name__": "ceres_check", "{entry}": {entry}}})
'''

STARTUP = '''import json
with open("pe_input.json") as f:
    json.load(f)
'''


def _input_file(text: str) -> tuple[str, str]:
    """Write a pe_input to the content-addressed cache once; return (path, sha256)."""
    h = hashlib.sha256(text.encode()).hexdigest()
    path = CACHE / f"{h}.json"
    if not path.is_file():
        CACHE.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(path)
    return str(path), h


CHAT_MBPP = (
    "Write an efficient Python function `{entry}` for the task below: it will be timed on large inputs. "
    "Reply with ONLY the code (the function plus any imports or helpers it needs) inside a single fenced code block. "
    "Do not add tests or a main entry point.\n\n{text}"
)


# MultiPL-E translations whose own tests do not compile (literals that do not match the signature's
# types, unescaped quotes, a parameter named after a D keyword): no solution can pass them.
BROKEN_MULTIPL_E = {
    "go": {"HumanEval/87", "Mbpp/75", "Mbpp/94", "Mbpp/240", "Mbpp/265", "Mbpp/425", "Mbpp/446", "Mbpp/563",
           "Mbpp/725", "Mbpp/753", "Mbpp/766"},
    "d": {"Mbpp/230"},
    "racket": {"Mbpp/563", "Mbpp/725"},
}
# EvalPlus cases with negative int arguments rely on Python's negative indexing
PY_NEGATIVE_INDEX = [["Mbpp", "611"]]

CHAT_EFFICIENT = CHAT_TEMPLATE.replace(
    "Reply with ONLY", "Make the implementation efficient: it will be timed on large inputs. Reply with ONLY", 1)


def _fits_cached(lang: str, task_id: str, sig: str, pe_hash: str, path: str, types: list | None) -> bool:
    """Whether the task's input converts losslessly to the signature (cached: inputs total ~530 MB)."""
    store = CACHE / "fits.json"
    seen = json.loads(store.read_text()) if store.is_file() else {}
    key = stable_hash([lang, task_id, sig, pe_hash])
    if key not in seen:
        calls = json.loads(Path(path).read_text(encoding="utf-8"))
        seen[key] = drivers.fits_call(calls, types) if types is not None else isinstance(calls, list)
        store.write_text(json.dumps(seen))
    return seen[key]


def _multipl_e_task(language: str, t: Task, task_id: str, path: str, pe_hash: str,
                    plus_test: str | None) -> tuple[Task | None, str, dict]:
    """EvalPerf task on top of the MultiPL-E one: same prompt and tests, plus the language's driver
    (perf call on pe_input.json; EvalPlus cases before the MultiPL-E tests)."""
    header = [l for l in t.prefix.splitlines() if l.strip()][-1]
    files: dict[str, str] = {}
    suffix = t.suffix
    if language == "go":
        entry, functype, types = drivers.go_signature(header)
        ret = drivers.go_return(functype)
        pkg = re.search(r"(?m)^package\s+(\w+)", t.prefix).group(1)
        files["ceres_perf_test.go"] = drivers.go_driver(pkg, entry)
        startup, sig = drivers.go_startup(pkg, functype), functype
    elif language == "d":
        entry, types = drivers.d_signature(header)
        ret = drivers.d_return(header)
        imports = "\n".join(l for l in t.prefix.splitlines() if l.startswith("import "))
        suffix = t.suffix + drivers.d_driver(entry)
        startup, sig = drivers.d_startup(imports, header, entry), header.strip()
    else:
        entry = re.match(r"\s*\(define\s+\(\s*([^\s()]+)", header).group(1)
        types, ret, sig = None, None, header.strip()
        suffix = drivers.racket_driver(entry) + t.suffix
        startup = drivers.racket_startup()
    if not _fits_cached(language, task_id, sig, pe_hash, path, types):
        return None, "input_does_not_fit_signature", {}
    parsed = plus_cases.parse(plus_test) if plus_test else None
    kept, dropped = plus_cases.cases(
        parsed, language, types, ret,
        float32=language == "d" and re.search(r"\bfloat\b", header) is not None,
        py_negative_index=task_id.split("_")[:2] in PY_NEGATIVE_INDEX,
        allowed_kinds=plus_cases.racket_kinds(t.suffix) if language == "racket" else None) if parsed else ([], 0)
    check_files, plus_hash = {}, None
    if kept:
        check_files["plus_tests.json"], plus_hash = _input_file(json.dumps({"cases": kept}))
    stats = {"plus_cases": len(kept), "plus_dropped": dropped, "plus_parsed": parsed is not None}
    return Task(
        task_id=task_id, prefix=t.prefix, suffix=suffix, completion_prompt=t.completion_prompt,
        chat_prompt=CHAT_EFFICIENT.format(lang=LANG_NAMES[language], fence=language, prompt=t.prefix),
        stop_tokens=t.stop_tokens,
        extra={"files": files, "check_files": check_files, "measure_files": {"pe_input.json": path},
               "files_hash": stable_hash([stable_hash(files), stable_hash(suffix), pe_hash, plus_hash]),
               "startup_program": startup, "censor_timeouts": True},
    ), "", stats


@benchmarks.register("evalperf")
class EvalPerf(Benchmark):
    id = "evalperf"
    languages = ("python", "go", "d", "racket")

    def load(self, language, revision=None, limit=None):
        from datasets import load_dataset
        rev = resolve_dataset_revision(REPO, revision)
        ds = load_dataset(REPO, split="test", revision=rev)
        plus_revs = {k: resolve_dataset_revision(v) for k, v in PLUS.items()}
        plus = {"HumanEval": {r["task_id"]: r for r in load_dataset(PLUS["HumanEval"], split="test", revision=plus_revs["HumanEval"])},
                "Mbpp": {f"Mbpp/{r['task_id']}": r for r in load_dataset(PLUS["Mbpp"], split="test", revision=plus_revs["Mbpp"])}}
        if language != "python":
            return self._load_multipl_e(language, ds, rev, limit, plus, plus_revs)
        tasks: list[Task] = []
        skipped: list[str] = []
        for row in ds:
            src, num = row["task_id"].split("/")
            entry = row["entry_point"]
            p = plus[src].get(row["task_id"])
            if p is None:
                skipped.append(row["task_id"])
                continue
            if src == "HumanEval":
                prefix, check = row["prompt"], p["test"] + f"\n\ncheck({entry})\n"
                completion, chat = prefix, CHAT.format(prompt=prefix)
            else:
                # EvalPerf's MBPP prompts give no signature (only a usage example), so the model writes the
                # whole function; a gold MBPP+ header would clash with the parameter names it picks.
                text = row["prompt"].strip().strip('"').strip()
                prefix, check = "", p["test"]
                completion, chat = f'"""\n{text}\n"""\n', CHAT_MBPP.format(entry=entry, text=text)
            path, pe_hash = _input_file(row["pe_input"])
            tasks.append(Task(
                task_id=f"{src}_{num}_{entry}",
                prefix=prefix,
                suffix=SUFFIX.format(entry=entry),
                completion_prompt=completion,
                chat_prompt=chat,
                stop_tokens=list(PY_STOPS),
                extra={"files": {"ceres_check.py": check},
                       "measure_files": {"pe_input.json": path},
                       "files_hash": stable_hash([stable_hash(check), pe_hash]),
                       "startup_program": STARTUP,
                       "censor_timeouts": True},
            ))
            if limit and len(tasks) >= limit:
                break
        meta = {"dataset": REPO, "revision": rev or "cached", "plus_revisions": plus_revs, "skipped": skipped,
                "hash": stable_hash([{**t.to_dict(), "extra": t.extra["files_hash"]} for t in tasks])}
        return tasks, meta

    def _load_multipl_e(self, language, ds, rev, limit, plus, plus_revs):
        """Correctness: the EvalPlus cases the language's signature can express, then the MultiPL-E tests."""
        multipl = {}
        for b, src in (("humaneval", "HumanEval"), ("mbpp", "Mbpp")):
            mtasks, _ = benchmarks.get(b)().load(language)
            for t in mtasks:
                if m := re.match(r"(?:HumanEval|mbpp)_(\d+)_", t.task_id):
                    multipl[(src, m.group(1))] = t
        tasks: list[Task] = []
        skipped: dict[str, str] = {}
        plus_stats: dict[str, dict] = {}
        for row in ds:
            src, num = row["task_id"].split("/")
            t = multipl.get((src, num))
            if t is None:
                skipped[row["task_id"]] = "not_in_multipl_e"
                continue
            if row["task_id"] in BROKEN_MULTIPL_E.get(language, ()):
                skipped[row["task_id"]] = "multipl_e_tests_do_not_compile"
                continue
            task_id = f"{src}_{num}_{row['entry_point']}"
            path, pe_hash = _input_file(row["pe_input"])
            p = plus[src].get(row["task_id"])
            try:
                task, why, stats = _multipl_e_task(language, t, task_id, path, pe_hash, p["test"] if p else None)
            except drivers.Unsupported as e:
                task, why, stats = None, f"unsupported_signature: {e}", {}
            if task is None:
                skipped[row["task_id"]] = why
                continue
            tasks.append(task)
            plus_stats[task_id] = stats
            if limit and len(tasks) >= limit:
                break
        meta = {"dataset": f"{REPO} x nuprl/MultiPL-E x EvalPlus", "revision": rev or "cached",
                "plus_revisions": plus_revs, "skipped": skipped, "evalplus_cases": plus_stats,
                "hash": stable_hash([{**t.to_dict(), "extra": t.extra["files_hash"]} for t in tasks])}
        return tasks, meta
