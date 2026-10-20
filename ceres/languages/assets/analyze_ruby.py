"""rubocop (style, pinned config) + built-in cognitive complexity calculator for Ruby."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from cc import ruby_cc  # noqa: E402
from common import emit, load_spec, sh, version  # noqa: E402

spec = load_spec()
f = spec["file"]
_, out, _ = sh(["rubocop", "--config", "/opt/ceres/config/rubocop.yml", "--format", "json", f])
lint = []
try:
    for o in json.loads(out)["files"][0]["offenses"]:
        lint.append({"line": o["location"]["start_line"], "rule": o["cop_name"]})
except Exception:
    lint = None
emit({"versions": {"linter": "rubocop " + (version(["rubocop", "--version"]) or "?"),
                   "readability_analyzer": "ceres-cc-ruby 0.1 (SonarSource-style)"},
      "functions": ruby_cc(Path(f).read_text()), "lint": lint})
