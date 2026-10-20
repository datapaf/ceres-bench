"""Checkstyle (google_checks, pinned) + SonarSource-style cognitive complexity for Java."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from cc import brace_cc  # noqa: E402
from common import emit, lint_regex, load_spec, sh, version  # noqa: E402

spec = load_spec()
f = spec["file"]
_, out, _ = sh(["java", "-jar", "/opt/checkstyle/checkstyle.jar", "-c", "/opt/checkstyle/google_checks.xml", f])
lint = lint_regex(out, r"^\[(?:WARN|ERROR)\]\s+\S+?:(\d+)(?::\d+)?:\s.*\[(\w+)\]\s*$")
emit({
    "versions": {"linter": version(["java", "-jar", "/opt/checkstyle/checkstyle.jar", "--version"]) or "checkstyle ?",
                 "readability_analyzer": "ceres-cc-brace 0.1 (SonarSource-style)"},
    "functions": brace_cc(Path(f).read_text(), "java"), "lint": lint,
})
