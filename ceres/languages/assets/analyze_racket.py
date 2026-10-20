"""raco review (style) + max s-expression nesting depth (substituted for cognitive complexity)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from cc import racket_depth  # noqa: E402
from common import emit, lint_regex, load_spec, sh, version  # noqa: E402

spec = load_spec()
f = spec["file"]
rc, out, err = sh(["raco", "review", f])
lint = lint_regex(out + "\n" + err, r"^\S*?:(\d+):\d+:?\s*(.+?)\s*$") if rc != 127 else None
emit({"versions": {"linter": "raco review " + (version(["raco", "--version"]) or "?"),
                   "readability_analyzer": "ceres-paren-depth 0.1"},
      "forms": racket_depth(Path(f).read_text()), "lint": lint})
