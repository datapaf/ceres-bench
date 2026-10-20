"""clippy (style) + rust-code-analysis cognitive complexity (built-in calculator as fallback)."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from cc import brace_cc  # noqa: E402
from common import emit, load_spec, sh, version  # noqa: E402

spec = load_spec()
f = spec["file"]

_, _, err = sh(["clippy-driver", "--edition", "2021", "--crate-type", "bin", "--emit=metadata",
                "-o", "/scratch/clippy.rmeta", "--error-format=json", f])
lint = []
for line in err.splitlines():
    try:
        d = json.loads(line)
    except ValueError:
        continue
    code = (d.get("code") or {}).get("code") or ""
    if code.startswith("clippy::"):
        spans = [s for s in d.get("spans", []) if s.get("is_primary")] or d.get("spans", [])
        if spans:
            lint.append({"line": spans[0]["line_start"], "rule": code})


def rca_functions():
    rc, out, _ = sh(["rust-code-analysis-cli", "-m", "-O", "json", "-p", f])
    if rc != 0 or not out.strip():
        return None
    res = []

    def walk(space):
        if space.get("kind") == "function":
            res.append({"name": space.get("name"), "start": space["start_line"], "end": space["end_line"],
                        "cc": space["metrics"]["cognitive"]["sum"]})
        for s in space.get("spaces", []):
            walk(s)

    walk(json.loads(out))
    return res


funcs = rca_functions()
analyzer = "rust-code-analysis " + (version(["rust-code-analysis-cli", "--version"]) or "")
if funcs is None:
    funcs, analyzer = brace_cc(Path(f).read_text(), "rust"), "ceres-cc-brace 0.1 (fallback)"
emit({"versions": {"linter": version(["clippy-driver", "--version"]) or "clippy ?", "readability_analyzer": analyzer.strip()},
      "functions": funcs, "lint": lint})
