"""flake8 (style) + complexipy (cognitive complexity) for Python."""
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

functions, cc_err = [], None
try:
    from complexipy import file_complexity
    fc = file_complexity(f)
    for fn in fc.functions:
        functions.append({"name": fn.name, "start": getattr(fn, "line_start", None) or 1,
                          "end": getattr(fn, "line_end", None) or 10**9,
                          "cc": fn.complexity})
except Exception as e:  # analyzer unavailable -> null, never 0
    cc_err = f"{type(e).__name__}: {e}"

emit({
    "versions": {"linter": "flake8 " + (version([sys.executable, "-m", "flake8", "--version"]) or "?").split()[0],
                 "readability_analyzer": "complexipy " + _pkg_version("complexipy")},
    "functions": functions if cc_err is None else None, "readability_error": cc_err,
    "lint": lint,
})
