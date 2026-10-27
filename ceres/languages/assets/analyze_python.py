"""flake8 (style) + complexipy (cognitive complexity) for Python."""
import ast
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from common import emit, lint_regex, load_spec, sh, version  # noqa: E402

def _pkg_version(name):
    from importlib.metadata import version as v
    try:
        return v(name)
    except Exception:
        return "?"


spec = load_spec()
f = spec["file"]

_, out, _ = sh([sys.executable, "-m", "flake8", "--isolated", "--max-line-length=100",
                "--format=%(row)d:%(code)s", f], cwd=spec["dir"])
lint = lint_regex(out, r"^(\d+):(\w+)")

def _spans(path):
    """complexipy (2.x) reports no line numbers: name -> [(start, end)] in source order, using its
    naming (`f` for top-level functions, `Cls::m` for methods; nested defs fold into the parent)."""
    spans = {}
    fn_types = (ast.FunctionDef, ast.AsyncFunctionDef)
    for node in ast.parse(Path(path).read_text()).body:
        if isinstance(node, fn_types):
            spans.setdefault(node.name, []).append((node.lineno, node.end_lineno))
        elif isinstance(node, ast.ClassDef):
            for m in node.body:
                if isinstance(m, fn_types):
                    spans.setdefault(f"{node.name}::{m.name}", []).append((m.lineno, m.end_lineno))
    return spans


functions, cc_err = [], None
try:
    from complexipy import file_complexity
    fc = file_complexity(f)
    spans = _spans(f)
    for fn in fc.functions:
        start, end = getattr(fn, "line_start", None), getattr(fn, "line_end", None)
        if start is None or end is None:
            if not spans.get(fn.name):
                continue  # cannot place it; attributing it to the region would count scaffolding/tests
            start, end = spans[fn.name].pop(0)
        functions.append({"name": fn.name, "start": start, "end": end, "cc": fn.complexity})
except Exception as e:  # analyzer unavailable -> null, never 0
    cc_err = f"{type(e).__name__}: {e}"

emit({
    "versions": {"linter": "flake8 " + (version([sys.executable, "-m", "flake8", "--version"]) or "?").split()[0],
                 "readability_analyzer": "complexipy " + _pkg_version("complexipy")},
    "functions": functions if cc_err is None else None, "readability_error": cc_err,
    "lint": lint,
})
