from __future__ import annotations

import re
from dataclasses import dataclass

from . import postprocess as pp
from .assets.cc import unbalanced_closers


@dataclass
class Plan:
    filename: str
    build: list[str] | None
    run: list[str]
    fail_on_stderr: bool = False  # exit-code tests whose framework reports failures only on stderr


class Language:
    """All language-specific knowledge lives in subclasses (R2)."""
    id = ""
    display = ""
    ext = ""
    image = ""                       # default local tag, overridable in config
    toolchain_cmd: list[str] = []    # prints the toolchain version
    analyzer_script = ""
    readability_metric = "cognitive_complexity"   # or "max_paren_nesting_depth" (Racket substitution)
    balance_style: str | None = None              # "c" | "d" | "go" | "racket" | None
    default_stop_tokens: list[str] = []
    header_re: str | None = None  # matches the scaffolding's open-function header; None = last non-blank prefix line

    def plan(self, program: str) -> Plan:
        raise NotImplementedError

    def startup_program(self, program: str) -> str:
        """A program that does nothing but load the same runtime/test framework as `program`;
        its measured cost is subtracted from the solution's (efficiency excludes start-up)."""
        raise NotImplementedError

    # --- generation -> program ---
    @staticmethod
    def extract_code(text: str) -> str:
        """Pull the body of the first markdown fence. Incomplete openers (e.g. '```go' with no
        newline/body) yield '' so assemble can mark the sample as empty_generation instead of
        injecting fence markers into the source (which breaks Go raw-string lexing, etc.)."""
        m = re.search(r"```[^\n`]*\n(.*?)(?:```|\Z)", text, re.S)
        if m:
            return m.group(1)
        if re.fullmatch(r"\s*```[^\n`]*\s*", text or ""):
            return ""
        return text

    @staticmethod
    def truncate(text: str, stops: list[str]) -> str:
        cut = len(text)
        for s in stops:
            i = text.find(s)
            if i != -1:
                cut = min(cut, i)
        return text[:cut]

    def extract(self, raw: str, mode: str = "chat", tags: tuple[str, ...] | None = None, header: str | None = None) -> str:
        """Raw model text -> code. Completion prompts already open the fence (or need none), so a
        fence in a completion closes the code; anything after it is prose, not a new block.
        Chat answers are cleaned of reasoning/template tokens and the block holding the solution
        (the one with the target header, else the longest in this language) is chosen."""
        if mode == "completion" and not raw.lstrip().startswith("```"):
            return raw.split("```", 1)[0]
        if mode == "completion":
            return self.extract_code(raw)
        return pp.choose_block(pp.clean_chat(raw), tags or self.fence_tags, header)

    def _header_line(self, prefix: str) -> str | None:
        for line in reversed(prefix.splitlines()):
            s = line.strip()
            if s and (self.header_re is None or re.match(self.header_re, line)):
                return s
        return None

    def _strip_echoed_header(self, code: str, prefix: str) -> str:
        """Drop everything up to and including a re-emitted open-function header.

        MultiPL-E prefixes end mid-function (`func f(...) {` / `def f():`); chat models often
        repeat that header, usually preceded by their own copy of the doc comment, package
        clause or imports. Leaving any of it in yields a duplicate definition, and truncating
        at stop tokens such as "\\nfunc" would then keep only the echoed comment.
        """
        header = self._header_line(prefix)
        if not header:
            return code
        stripped = code.lstrip()
        if stripped.startswith(header) and stripped[len(header):][:1] not in ("\n", "\r", ""):
            return stripped[len(header):]
        lines = code.splitlines(keepends=True)
        for i, line in enumerate(lines):
            s = line.strip()
            # D scaffolding stops before the brace; echoes usually keep it on the header line.
            if s.startswith(header) and s[len(header):].strip() in ("", "{"):
                tail = s[len(header):].strip()
                return (tail + "\n" if tail else "") + "".join(lines[i + 1:])
        return code

    def assemble(self, task, raw: str, mode: str = "chat") -> dict:
        """Return {program, region:[first,last], error}. Empty/unusable output -> error (R:§7 'errored')."""
        header = self._header_line(task.prefix) if task.prefix.strip() else None
        code = self.extract(raw, mode, header=header)
        if mode == "chat" and not code.strip():
            return self._empty()
        if mode == "chat" and not task.prefix.strip():
            return self._splice(task.prefix, code, task.suffix)        # whole-program tasks (LiveCodeBench)
        if mode == "chat" and header:
            loc = self.locate(code, header)
            if loc is not None:
                return self._assemble_chat(task, header, loc)
        pre = task.prefix.strip()
        if pre and code.lstrip().startswith(pre):          # chat models often echo the given scaffolding
            code = code.lstrip()[len(pre):]
        else:
            code = self._strip_echoed_header(code, task.prefix)
        stops = list(dict.fromkeys(task.stop_tokens + self.default_stop_tokens))
        if mode == "chat":
            # A chat answer without the header is a bare body. Only line-anchored stops can end
            # it; "\n\n" (Ruby/D) or Go's bare "struct" would cut it mid-body.
            stops = [s for s in stops if s.startswith("\n") and s.strip()]
        code = self.truncate(code, stops)
        if not code.strip() or code.lstrip().startswith("```"):
            return self._empty()
        return self._splice(task.prefix, code, task.suffix)

    @staticmethod
    def _empty() -> dict:
        return {"program": None, "region": None, "error": "empty_generation"}

    @staticmethod
    def _splice(prefix: str, model: str, suffix: str, tail: str = "") -> dict:
        start = prefix.count("\n") + 1
        end = start + model.rstrip("\n").count("\n")
        return {"program": prefix + model + suffix + tail, "region": [start, end], "error": None}

    # --- chat answers: target body + model-authored support code ---
    fence_tags: tuple[str, ...] = ()
    closer: str | None = "}"   # token ending a function; dropped from the body when the suffix supplies it

    def target_name(self, header: str) -> str | None:
        m = re.search(r"(\w+)\s*\(", header)
        return m.group(1) if m else None

    def locate(self, code: str, header: str) -> pp.Located | None:
        raise NotImplementedError

    def items(self, text: str, member: bool) -> list[tuple[str, str, str | None]]:
        """[(source, kind, name)]; kind: 'import' | 'def' | 'drop'. `member` = inside the enclosing class."""
        raise NotImplementedError

    def defined_names(self, scaffold: str) -> set[str]:
        return set()

    def inject_imports(self, prefix: str, imports: list[str], kept: str, answer: str) -> str | None:
        """Hoist imports into the scaffolding (languages that require them at the top); None = place inline.
        kept: the model code that ends up in the program; answer: everything the model wrote."""
        return None

    def _assemble_chat(self, task, header: str, loc: pp.Located) -> dict:
        target = self.target_name(header)
        taken = self.defined_names(task.prefix + task.suffix) | {target}
        keep: dict[str, list[str]] = {"import": [], "top": [], "member": []}

        def collect(text: str, member: bool):
            for src, kind, name in self.items(text, member):
                if kind == "drop" or (kind == "def" and name in taken):
                    continue
                if kind == "import" and src.strip() in task.prefix:
                    continue
                if kind == "def" and name:
                    taken.add(name)
                keep["import" if kind == "import" else ("member" if member else "top")].append(src.strip("\n"))

        collect(loc.before + "\n" + loc.after, False)
        if loc.container:
            collect(loc.container[0] + "\n" + loc.container[1], True)

        body = loc.body
        first, nl, rest = body.partition("\n")
        if nl and not first.strip():          # header line had nothing after the header itself
            body = rest
        closer_in_suffix = bool(self.closer) and task.suffix.lstrip().startswith(self.closer)
        if closer_in_suffix and body.rstrip().endswith(self.closer):
            body = body.rstrip()[:-len(self.closer)].rstrip(" \t")
        if not body.strip():
            return self._empty()
        if not body.endswith("\n"):
            body += "\n"

        prefix = task.prefix
        support = keep["top"]
        if keep["import"]:
            kept = body + "\n".join(support + keep["member"])
            answer = "\n".join([loc.before, loc.body, loc.after, *(loc.container or ())])
            hoisted = self.inject_imports(prefix, keep["import"], kept, answer)
            if hoisted is None:
                support = ["\n".join(keep["import"])] + support
            else:
                prefix = hoisted
        inside, outside = (keep["member"], support) if loc.container else (support, [])
        block = "\n\n".join(inside)
        if not block:
            return self._splice(prefix, body, task.suffix, self._tail(outside))
        if closer_in_suffix:
            # helpers go right after the scaffolding's closer line (still inside a container class)
            nl = task.suffix.find("\n", task.suffix.find(self.closer))
            head, rest = (task.suffix, "") if nl == -1 else (task.suffix[:nl + 1], task.suffix[nl + 1:])
            return self._splice(prefix, body + head + "\n" + block + "\n", rest, self._tail(outside))
        return self._splice(prefix, body + "\n" + block + "\n", task.suffix, self._tail(outside))

    @staticmethod
    def _tail(chunks: list[str]) -> str:
        return ("\n\n" + "\n\n".join(chunks) + "\n") if chunks else ""

    # --- analysis ---
    def analysis_source(self, program: str) -> str:
        if self.balance_style:
            closers = unbalanced_closers(program, self.balance_style)
            if closers:
                return program.rstrip("\n") + "\n" + closers + "\n"
        return program

    def summarize_analysis(self, raw: dict, program: str, region: list[int]) -> dict:
        lo, hi = region

        def overlaps(a: int, b: int) -> bool:
            return a <= hi and b >= lo

        lines = program.splitlines()[lo - 1:hi]
        loc = sum(1 for l in lines if l.strip())
        out = {"loc": loc, "cognitive_complexity": None, "max_paren_nesting_depth": None,
               "linter_score": None, "violations_per_100_loc": None, "versions": raw.get("versions", {})}
        if self.readability_metric == "cognitive_complexity":
            fns = raw.get("functions")
            if fns is not None:
                # Functions defined in the region, plus any open function started in scaffolding
                # that the model is completing. No overlap → null (unavailable), never 0 (R8).
                chosen = [f for f in fns if lo <= f["start"] <= hi or (f["start"] < lo and f["end"] >= lo)]
                out["cognitive_complexity"] = sum(f["cc"] for f in chosen) if chosen else None
        else:
            forms = raw.get("forms")
            if forms is not None:
                ds = [f["depth"] for f in forms if overlaps(f["start"], f["end"])]
                out["max_paren_nesting_depth"] = max(ds) if ds else None
        lint = raw.get("lint")
        if lint is not None:
            n = sum(1 for v in lint if lo <= v["line"] <= hi)  # violations on scaffolding lines are discarded (R9)
            out["linter_score"] = n
            out["violations_per_100_loc"] = 100.0 * n / loc if loc else None
        return out
