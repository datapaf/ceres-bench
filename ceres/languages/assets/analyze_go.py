"""revive + gofmt (style) and SonarSource-style cognitive complexity for Go."""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from cc import brace_cc  # noqa: E402
from common import emit, load_spec, sh, version  # noqa: E402

spec = load_spec()
d = Path(spec["dir"])
f = Path(spec["file"])

sh(["go", "mod", "init", "ceres"], cwd=str(d))
lint = []

_, out, _ = sh(["revive", "-formatter", "json", "./..."], cwd=str(d))
try:
    items = json.loads(out or "[]") or []
except ValueError:
    items = []
for item in items:
    start = (item.get("Position") or {}).get("Start") or {}
    if start.get("Filename") and Path(start["Filename"]).name != f.name:
        continue
    if start.get("Line"):
        lint.append({"line": int(start["Line"]), "rule": item.get("RuleName") or "revive"})

# Each original line gofmt would rewrite is one violation. Indentation made of spaces is normalised to
# tabs first: models imitate the 4-space style of the prompt, which would otherwise flag nearly every line
# and drown the real style signal. Other gofmt differences (spacing, alignment, blank lines) still count.
def _tabs(line: str) -> str:
    n = len(line) - len(line.lstrip(" "))
    return "\t" * (n // 4) + " " * (n % 4) + line[n:] if n and not line.lstrip(" ").startswith("*") else line


norm = d / "ceres_norm.go"
norm.write_text("\n".join(_tabs(x) for x in f.read_text().split("\n")))
_, diff, _ = sh(["gofmt", "-d", norm.name], cwd=str(d))
norm.unlink()
line = 0
for row in (diff or "").splitlines():
    if m := re.match(r"@@ -(\d+)", row):
        line = int(m.group(1))
    elif row.startswith("---") or row.startswith("+++") or not line:
        continue
    elif row.startswith("-"):
        lint.append({"line": line, "rule": "gofmt"})
        line += 1
    elif not row.startswith("+"):
        line += 1

emit({
    "versions": {
        "linter": f"{version(['revive', '-version']) or 'revive ?'} + gofmt {version(['go', 'version']) or '?'}",
        "readability_analyzer": "ceres-cc-brace 0.1 (SonarSource-style)",
    },
    "functions": brace_cc(f.read_text(), "go"),
    "lint": lint,
})
