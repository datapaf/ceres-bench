"""Helpers shared by the in-container analyzer scripts."""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path


def sh(cmd: list[str], timeout: int = 120, cwd: str | None = None) -> tuple[int, str, str]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=cwd)
        return p.returncode, p.stdout, p.stderr
    except FileNotFoundError:
        return 127, "", f"{cmd[0]}: not found"
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"


def version(cmd: list[str]) -> str | None:
    rc, out, err = sh(cmd, timeout=30)
    if rc != 0:
        return None
    return (out or err).strip().splitlines()[0] if (out or err).strip() else None


def load_spec() -> dict:
    return json.loads(Path(sys.argv[1]).read_text())


def lint_regex(text: str, pattern: str) -> list[dict]:
    """Extract {line, rule} from linter output using a regex with groups (line, rule)."""
    out = []
    for m in re.finditer(pattern, text, re.M):
        out.append({"line": int(m.group(1)), "rule": m.group(2)})
    return out


def emit(result: dict) -> None:
    print(json.dumps(result))
