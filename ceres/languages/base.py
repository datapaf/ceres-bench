from __future__ import annotations

import re
from dataclasses import dataclass

from .assets.cc import unbalanced_closers


@dataclass
class Plan:
    filename: str
    build: list[str] | None
    run: list[str]


class Language:
    """All language-specific knowledge lives in subclasses (R2)."""
    id = ""
    display = ""
    ext = ""
    image = ""                       # default local tag, overridable in config
    toolchain_cmd: list[str] = []    # prints the toolchain version
    analyzer_script = ""
    readability_metric = "cognitive_complexity"   # or "max_paren_nesting_depth" (Racket substitution)
    balance_style: str | None = None              # "c" | "d" | "racket" | None
    default_stop_tokens: list[str] = []

    def plan(self, program: str) -> Plan:
        raise NotImplementedError

    # --- generation -> program ---
    @staticmethod
    def extract_code(text: str) -> str:
        m = re.search(r"```[^\n`]*\n(.*?)(?:```|\Z)", text, re.S)
        return m.group(1) if m else text

    @staticmethod
    def truncate(text: str, stops: list[str]) -> str:
        cut = len(text)
        for s in stops:
            i = text.find(s)
            if i != -1:
                cut = min(cut, i)
        return text[:cut]

    def assemble(self, task, raw: str) -> dict:
        """Return {program, region:[first,last], error}. Empty/unusable output -> error (R:§7 'errored')."""
        code = self.extract_code(raw) if "```" in raw else raw
        pre = task.prefix.strip()
        if pre and code.lstrip().startswith(pre):          # chat models often echo the given scaffolding
            code = code.lstrip()[len(pre):]
        code = self.truncate(code, list(dict.fromkeys(task.stop_tokens + self.default_stop_tokens)))
        if not code.strip():
            return {"program": None, "region": None, "error": "empty_generation"}
        start = task.prefix.count("\n") + 1
        end = start + code.rstrip("\n").count("\n")
        return {"program": task.prefix + code + task.suffix, "region": [start, end], "error": None}

    def assemble_reference(self, task, region_text: str) -> dict:
        start = task.prefix.count("\n") + 1
        return {"program": task.prefix + region_text + task.suffix,
                "region": [start, start + region_text.rstrip("\n").count("\n")], "error": None}

    # --- analysis ---
    def analysis_source(self, program: str) -> str:
        if self.balance_style:
            closers = unbalanced_closers(program, self.balance_style)
            if closers:
                return program.rstrip("\n") + "\n" + closers + "\n"
        return program

    def summarize_analysis(self, raw: dict, program: str, region: list[int]) -> dict:
        lo, hi = region
        overlaps = lambda a, b: a <= hi and b >= lo  # noqa: E731
        lines = program.splitlines()[lo - 1:hi]
        loc = sum(1 for l in lines if l.strip())
        out = {"loc": loc, "cognitive_complexity": None, "max_paren_nesting_depth": None,
               "linter_score": None, "violations_per_100_loc": None, "versions": raw.get("versions", {})}
        if self.readability_metric == "cognitive_complexity":
            fns = raw.get("functions")
            if fns is not None:
                out["cognitive_complexity"] = sum(f["cc"] for f in fns if overlaps(f["start"], f["end"]))
        else:
            forms = raw.get("forms")
            if forms is not None:
                ds = [f["depth"] for f in forms if overlaps(f["start"], f["end"])]
                out["max_paren_nesting_depth"] = max(ds) if ds else 0
        lint = raw.get("lint")
        if lint is not None:
            n = sum(1 for v in lint if lo <= v["line"] <= hi)  # violations on scaffolding lines are discarded (R9)
            out["linter_score"] = n
            out["violations_per_100_loc"] = 100.0 * n / loc if loc else None
        return out
