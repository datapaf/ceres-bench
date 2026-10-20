"""Dependency-free cognitive-complexity / nesting calculators.

Used inside language containers (mounted at /opt/ceres) and by the host for brace balancing.
Cognitive complexity follows the SonarSource model: +1 per branching structure, plus the
current nesting level for structures that nest; +1 per change of boolean operator sequence;
`else`/`elif` add +1 without a nesting penalty.
"""
from __future__ import annotations

import bisect
import re


# ----------------------------------------------------------------- source scrubbing
def scrub_c_like(text: str, nested_comments: bool = False, backtick: bool = False) -> str:
    """Blank out comments and string/char literals, preserving offsets and newlines."""
    out = list(text)
    i, n = 0, len(text)

    def blank(a, b):
        for k in range(a, min(b, n)):
            if out[k] != "\n":
                out[k] = " "

    while i < n:
        c = text[i]
        two = text[i:i + 2]
        if two == "//":
            j = text.find("\n", i)
            j = n if j < 0 else j
            blank(i, j)
            i = j
        elif two == "/*" or (nested_comments and two == "/+"):
            close_ = "*/" if two == "/*" else "+/"
            depth, j = 1, i + 2
            while j < n and depth:
                t = text[j:j + 2]
                if t == close_:
                    depth -= 1
                    j += 2
                elif nested_comments and t == two:
                    depth += 1
                    j += 2
                else:
                    j += 1
            blank(i, j)
            i = j
        elif c == '"' or (backtick and c == "`"):
            j = i + 1
            while j < n and text[j] != c:
                j += 2 if text[j] == "\\" and c == '"' else 1
            blank(i + 1, j)
            i = j + 1
        elif c == "'":
            m = re.match(r"'(\\.[^']*|[^\\'])'", text[i:i + 12])
            if m:
                blank(i + 1, i + m.end() - 1)
                i += m.end()
            else:
                i += 1  # lifetime / apostrophe
        else:
            i += 1
    return "".join(out)


def scrub_hash_comments(text: str) -> str:
    out, i, n = list(text), 0, len(text)
    while i < n:
        c = text[i]
        if c in "\"'":
            j = i + 1
            while j < n and text[j] != c and text[j] != "\n":
                j += 2 if text[j] == "\\" else 1
            for k in range(i + 1, min(j, n)):
                out[k] = " "
            i = j + 1
        elif c == "#":
            j = text.find("\n", i)
            j = n if j < 0 else j
            for k in range(i, j):
                out[k] = " "
            i = j
        else:
            i += 1
    return "".join(out)


def unbalanced_closers(text: str, style: str = "c") -> str:
    """Closing delimiters needed to make `text` structurally complete (brace-balancing, R8)."""
    if style == "racket":
        s = scrub_racket(text)
        stack = []
        for ch in s:
            if ch in "([{":
                stack.append(ch)
            elif ch in ")]}" and stack:
                stack.pop()
        return "".join({"(": ")", "[": "]", "{": "}"}[c] for c in reversed(stack))
    s = scrub_c_like(text, nested_comments=style == "d", backtick=style == "d")
    depth = 0
    for ch in s:
        depth += ch == "{"
        depth -= ch == "}" and depth > 0
    return "}" * depth


# ----------------------------------------------------------------- brace languages
CONTROL = re.compile(r"^(else\s+if|if|for|foreach_reverse|foreach|while|switch|catch|match|loop|else|do|try|finally|synchronized)\b")
INCR = {"if", "for", "foreach", "foreach_reverse", "while", "switch", "catch", "match", "loop", "do"}
TYPE_RE = re.compile(r"\b(class|struct|impl|interface|enum|trait|mod|module|union|extern)\b")
FUNC_END = re.compile(r"\)\s*(?:->\s*[^{;]*|const|pure|nothrow|@\w+|throws\s+[\w.,\s]+|override|final|\bwhere\b[^{]*)*\s*$")
OPS = re.compile(r"&&|\|\|")
TERNARY = re.compile(r"\?(?![?.:])")


def _bool_ops(h: str) -> int:
    ops = OPS.findall(h)
    return sum(1 for i, o in enumerate(ops) if i == 0 or ops[i - 1] != o)


def brace_cc(text: str, lang: str) -> list[dict]:
    s = scrub_c_like(text, nested_comments=lang == "d", backtick=lang == "d")
    nl = [m.start() for m in re.finditer("\n", s)]
    line_of = lambda p: bisect.bisect_left(nl, p) + 1  # noqa: E731
    ternary = lang != "rust"

    funcs: list[dict] = []
    stack: list[dict] = []
    cur: dict | None = None
    nesting = 0
    hs = 0
    paren = 0

    def expr_cost(h: str) -> int:
        c = _bool_ops(h)
        if ternary:
            c += len(TERNARY.findall(h)) * (1 + nesting)
        return c

    for i, ch in enumerate(s):
        if ch in "([":
            paren += 1
        elif ch in ")]":
            paren = max(0, paren - 1)
        if paren or ch not in ";{}":
            continue
        raw = s[hs:i]
        h = raw.strip()
        start_pos = hs + (len(raw) - len(raw.lstrip()))
        if ch == "{":
            m = CONTROL.match(h) if cur is not None else None
            if m:
                w = m.group(1)
                w0 = w.split()[0]
                if w in ("else", "else if"):
                    cur["cc"] += 1
                elif w0 in INCR:
                    cur["cc"] += 1 + nesting
                cur["cc"] += expr_cost(h)
                nest_added = w in ("else if", "else") or w0 in INCR
                stack.append({"k": "ctl", "n": nest_added})
                nesting += nest_added
            elif cur is None and (re.fullmatch(r"(?:@\w+\s+)*unittest", h) or ("(" in h and (re.search(r"\bfn\b", h) or FUNC_END.search(h)))) and not TYPE_RE.search(h.split("(")[0]) and "=" not in h.split("(")[0]:
                nm = re.findall(r"(\w+)\s*(?:<[^>]*>)?\s*\(", h)
                cur = {"name": nm[-1] if nm else "unittest", "start": line_of(start_pos), "cc": 0}
                nesting = 0
                stack.append({"k": "fn", "n": False})
            elif cur is None and TYPE_RE.search(h):
                stack.append({"k": "type", "n": False})
            else:
                if cur is not None:
                    cur["cc"] += expr_cost(h)
                stack.append({"k": "gen", "n": False})
        elif ch == "}":
            if cur is not None:
                cur["cc"] += expr_cost(h)
            if stack:
                e = stack.pop()
                if e["n"]:
                    nesting -= 1
                if e["k"] == "fn" and cur is not None:
                    cur["end"] = line_of(i)
                    funcs.append(cur)
                    cur, nesting = None, 0
        else:  # ';'
            if cur is not None:
                cur["cc"] += expr_cost(h)
                m = re.match(r"^(if|for|foreach|while)\b", h)
                prev = s[:hs].rstrip()[-1:]
                if m and not (m.group(1) == "while" and prev == "}"):
                    cur["cc"] += 1 + nesting
        hs = i + 1
    return funcs


# ----------------------------------------------------------------- ruby
def ruby_cc(text: str) -> list[dict]:
    s = scrub_hash_comments(text)
    funcs: list[dict] = []
    stack: list[dict] = []
    cur: dict | None = None
    nesting = 0
    for ln, line in enumerate(s.split("\n"), 1):
        t = line.strip()
        if not t:
            continue
        ops = OPS.findall(t) + re.findall(r"\b(?:and|or)\b", t)
        opc = sum(1 for k, o in enumerate(ops) if k == 0 or ops[k - 1] != o)
        if cur is not None:
            cur["cc"] += opc
        m = re.match(r"^(?:\w+\s*=\s*|return\s+)?(def|if|unless|while|until|case|begin|for|class|module)\b", t)
        if m:
            w = m.group(1)
            if w == "def" and cur is None:
                nm = re.match(r"def\s+(?:self\.)?([\w?!=]+)", t)
                cur = {"name": nm.group(1) if nm else "?", "start": ln, "cc": 0}
                nesting = 0
                stack.append({"k": "fn", "n": False})
            elif w in ("if", "unless", "while", "until", "for", "case") and cur is not None:
                cur["cc"] += 1 + nesting
                nesting += 1
                stack.append({"k": "ctl", "n": True})
            else:
                stack.append({"k": "gen", "n": False})
            # one-liners such as `if x then y end` close themselves
            if re.search(r"\bend\s*$", t) and re.search(r"\bthen\b|;", t):
                e = stack.pop()
                if e["n"]:
                    nesting -= 1
        elif re.match(r"^(elsif|else|rescue|ensure)\b", t):
            if cur is not None and not t.startswith("ensure"):
                cur["cc"] += 1
        elif re.match(r"^end\b", t):
            if stack:
                e = stack.pop()
                if e["n"]:
                    nesting -= 1
                if e["k"] == "fn" and cur is not None:
                    cur["end"] = ln
                    funcs.append(cur)
                    cur, nesting = None, 0
        else:
            if re.search(r"\bdo(?:\s*\|[^|]*\|)?\s*$", t):
                stack.append({"k": "gen", "n": False})
            elif cur is not None and re.search(r"\S\s+(if|unless|while|until)\s", t):
                cur["cc"] += 1 + nesting
    return funcs


# ----------------------------------------------------------------- racket
def scrub_racket(text: str) -> str:
    out, i, n = list(text), 0, len(text)

    def blank(a, b):
        for k in range(a, min(b, n)):
            if out[k] != "\n":
                out[k] = " "

    while i < n:
        c = text[i]
        if c == ";":
            j = text.find("\n", i)
            j = n if j < 0 else j
            blank(i, j)
            i = j
        elif text.startswith("#|", i):
            depth, j = 1, i + 2
            while j < n and depth:
                if text.startswith("|#", j):
                    depth -= 1
                    j += 2
                elif text.startswith("#|", j):
                    depth += 1
                    j += 2
                else:
                    j += 1
            blank(i, j)
            i = j
        elif c == '"':
            j = i + 1
            while j < n and text[j] != '"':
                j += 2 if text[j] == "\\" else 1
            blank(i, j + 1)
            i = j + 1
        elif text.startswith("#\\", i):
            blank(i, i + 3)
            i += 3
        else:
            i += 1
    return "".join(out)


def racket_depth(text: str) -> list[dict]:
    """Top-level forms with their maximum parenthesis nesting depth."""
    s = scrub_racket(text)
    forms, depth, mx, start = [], 0, 0, 0
    line, form_start_pos = 1, 0
    for i, ch in enumerate(s):
        if ch == "\n":
            line += 1
        elif ch in "([{":
            if depth == 0:
                start, mx, form_start_pos = line, 0, i
            depth += 1
            mx = max(mx, depth)
        elif ch in ")]}" and depth > 0:
            depth -= 1
            if depth == 0:
                head = s[form_start_pos:i + 1]
                m = re.match(r"\(\s*define\s+\(?\s*([^\s()]+)", head)
                forms.append({"name": m.group(1) if m else "form", "start": start, "end": line, "depth": mx})
    return forms
