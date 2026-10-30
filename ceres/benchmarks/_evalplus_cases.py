"""EvalPlus `+` test cases as language-neutral JSON for the EvalPerf drivers of other languages.

An EvalPlus test is `inputs = [...]`, `results = [...]` plus `assertion(candidate(*inp), exp, atol)`:
exact equality, or np.allclose(rtol=1e-7) with atol (1e-6 when the expected value is float(s) and the
test gives 0); a few MBPP tests compare set(out) == set(exp). Each case becomes
[args, expected, tol, unordered]; the drivers apply the same rule. Tests built differently (expected
values computed by a reference function at test time) yield no cases.
"""
from __future__ import annotations

import ast
import math
import re
import struct

from . import _evalperf_drivers as drivers


class Drop(ValueError):
    pass


def _literal(node):
    try:
        return ast.literal_eval(node)
    except ValueError:
        # MBPP+ literals may use `inf`/`nan` names (imported by the test); evaluate with nothing else in scope
        return eval(compile(ast.Expression(node), "<evalplus>", "eval"), {"__builtins__": {}, "inf": math.inf, "nan": math.nan})


def parse(test_code: str) -> dict | None:
    tree = ast.parse(test_code)
    vals = {}
    for n in ast.walk(tree):
        if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name) \
                and n.targets[0].id in ("inputs", "results"):
            vals[n.targets[0].id] = _literal(n.value)
    calls = [l.strip() for l in test_code.splitlines() if "assertion(" in l and not l.lstrip().startswith("def ")]
    if set(vals) != {"inputs", "results"} or len(calls) != 1 or not re.search(r"\(\*inp\),\s*exp,", calls[0]):
        return None
    m = re.search(r",\s*([0-9.eE+-]+)\s*\)\s*$", calls[0])
    return {"inputs": vals["inputs"], "results": vals["results"], "atol": float(m.group(1)) if m else 0.0,
            "unordered": "set(out)" in test_code}


def to_json(v, flags: dict):
    """Python value -> JSON value; tuples become lists, sets sorted lists (flags['set']), dict keys strings
    (flags['nonstr_keys'] when a key was not a string)."""
    if v is None or isinstance(v, (bool, str)):
        return v
    if isinstance(v, int):
        return v
    if isinstance(v, float):
        if not math.isfinite(v):
            raise Drop("non-finite float")
        return v
    if isinstance(v, (list, tuple)):
        return [to_json(x, flags) for x in v]
    if isinstance(v, (set, frozenset)):
        flags["set"] = True
        return sorted((to_json(x, flags) for x in v), key=repr)
    if isinstance(v, dict):
        if any(not isinstance(k, str) for k in v):
            flags["nonstr_keys"] = True
        return {str(to_json(k, flags)): to_json(x, flags) for k, x in v.items()}
    raise Drop(f"unsupported value {type(v).__name__}")


def _is_floats(x) -> bool:
    return isinstance(x, float) or (isinstance(x, (list, tuple)) and bool(x) and all(isinstance(i, float) for i in x))


def _walk(v):
    yield v
    if isinstance(v, (list, tuple, set, frozenset)):
        for x in v:
            yield from _walk(x)
    elif isinstance(v, dict):
        for k, x in v.items():
            yield from _walk(k)
            yield from _walk(x)


def _racket_ambiguous(inp, exp, task_has_none: bool) -> bool:
    """Python's True == 1 and the driver's null -> #f make cases mixing bools with numbers (or with None
    anywhere in the task) meaningless."""
    ins = list(_walk(list(inp)))
    if not any(isinstance(x, bool) for x in ins):
        return False
    return task_has_none or any(isinstance(x, (int, float)) and not isinstance(x, bool)
                                for x in ins + list(_walk(exp)))


def _kind(x) -> str | None:
    if isinstance(x, bool):
        return "bool"
    if isinstance(x, float):
        return "float"
    if isinstance(x, str):
        return "str"
    return None


def racket_kinds(tests: str) -> set[str]:
    """Scalar kinds the MultiPL-E Racket tests pass besides integers; the untyped translation has no other
    signature to tell e.g. a list of numbers from a list of strings."""
    kinds = set()
    if '"' in tests:
        kinds.add("str")
    if re.search(r"\d\.\d", tests):
        kinds.add("float")
    if re.search(r"#[tf]\b|#true|#false", tests):
        kinds.add("bool")
    return kinds


def _not_f32(inp) -> bool:
    return any(isinstance(x, float) and abs(x) < 3e38 and struct.unpack("f", struct.pack("f", x))[0] != x for x in _walk(list(inp)))


def _negative_int(inp) -> bool:
    return any(isinstance(x, int) and not isinstance(x, bool) and x < 0 for x in _walk(list(inp)))


def cases(parsed: dict, language: str, arg_types: list | None, ret_type, *,
          float32: bool = False, py_negative_index: bool = False,
          allowed_kinds: set[str] | None = None) -> tuple[list, int]:
    """(cases that the language can express, number dropped). arg_types/ret_type None = untyped (Racket).
    float32: the signature uses 32-bit floats (D `float`), so discrete results on inexact float inputs may flip.
    py_negative_index: the task indexes with an int argument, where Python allows negative indices."""
    out, dropped = [], 0
    task_has_none = any(x is None for inp in parsed["inputs"] for x in _walk(list(inp)))
    for inp, exp in zip(parsed["inputs"], parsed["results"]):
        flags: dict = {}
        try:
            args, want = to_json(list(inp), flags), to_json(exp, flags)
        except Drop:
            dropped += 1
            continue
        if (float32 and not _is_floats(exp) and _not_f32(inp)) or (py_negative_index and _negative_int(inp)):
            dropped += 1
            continue
        if language == "racket":
            # read-json keys are symbols; integer-keyed hashes cannot be rebuilt
            ok = not flags.get("nonstr_keys") and not _racket_ambiguous(inp, exp, task_has_none) and (
                allowed_kinds is None
                or all(k is None or k in allowed_kinds for k in map(_kind, _walk(list(inp)))))
        else:
            ok = drivers.fits_call([args], arg_types) and ret_type is not None and drivers.fits(want, ret_type)
        if not ok:
            dropped += 1
            continue
        tol = parsed["atol"] or (1e-6 if _is_floats(exp) else 0.0)
        out.append([args, want, tol, bool(parsed["unordered"] or flags.get("set"))])
    return out, dropped
