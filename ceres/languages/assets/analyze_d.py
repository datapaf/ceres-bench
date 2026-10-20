"""dscanner --styleCheck (style) + brace-based cognitive complexity for D."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from cc import brace_cc  # noqa: E402
from common import emit, lint_regex, load_spec, sh, version  # noqa: E402

spec = load_spec()
f = spec["file"]
rc, out, err = sh(["dscanner", "--styleCheck", f])
lint = lint_regex(out, r"\((\d+):\d+\)\[(\w+)\]") if rc != 127 else None
emit({"versions": {"linter": "dscanner " + (version(["dscanner", "--version"]) or "?"),
                   "readability_analyzer": "ceres-cc-brace 0.1 (SonarSource-style; cogito unavailable)"},
      "functions": brace_cc(Path(f).read_text(), "d"), "lint": lint})
