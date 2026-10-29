"""Chat-answer post-processing: raw assistant text -> target-function body + model-authored support code.

Chat models answer with whole programs, not continuations: they repeat the scaffolding's function
header, add helpers/imports/types, and often append tests or a `main`. The scaffolding (prefix +
suffix) stays authoritative; from the answer we take the target function's body (located by
language structure, not by completion stop tokens) and the support code it may depend on.
"""
from __future__ import annotations

import ast
import re
from dataclasses import dataclass

from .assets.cc import scrub_c_like, scrub_racket

# ----------------------------------------------------------------- answer cleaning
_HARMONY_FINAL = re.compile(r"<\|channel\|>\s*final\s*(?:<\|constrain\|>\s*\w+\s*)?<\|message\|>")
_SPECIAL = re.compile(r"<\|[a-z_]+\|>(?:assistant|user|system)?|<(?:start|end)_of_turn>(?:model|user)?|<eos>")
_FENCE = re.compile(r"^[ \t]*```[ \t]*([^\n`]*)\n(.*?)(?:^[ \t]*```[ \t]*$|\Z)", re.S | re.M)


def _byte_level_table() -> dict[str, int]:
    """Inverse of the GPT-2 byte<->unicode table used by byte-level BPE tokenizers."""
    bs = list(range(33, 127)) + list(range(161, 173)) + list(range(174, 256))
    cs, n = bs[:], 0
    for b in range(256):
        if b not in bs:
            bs.append(b)
            cs.append(256 + n)
            n += 1
    return {chr(c): b for b, c in zip(bs, cs)}


_BYTE_LEVEL = _byte_level_table()


def undo_byte_level_bpe(text: str) -> str:
    """Some servers return raw byte-level BPE tokens (`Ġ` = space, `Ċ` = newline, `ĉ` = tab) instead of
    text. Real text always has a space or newline, so their total absence plus a marker means raw tokens."""
    if " " in text or "\n" in text or not ("Ġ" in text or "Ċ" in text):
        return text
    raw = bytearray()
    for ch in text:
        raw += bytes([_BYTE_LEVEL[ch]]) if ch in _BYTE_LEVEL else ch.encode("utf-8")
    return raw.decode("utf-8", errors="replace")


def clean_chat(text: str) -> str:
    """Drop reasoning and leaked chat-template tokens (gpt-oss harmony, <think>, Gemma turn markers)."""
    text = undo_byte_level_bpe(text)
    m = list(_HARMONY_FINAL.finditer(text))
    if m:
        text = text[m[-1].end():]
    if "</think>" in text:
        text = text.rsplit("</think>", 1)[1]
    elif "<think>" in text:                     # reasoning never finished: no committed answer
        text = text.split("<think>", 1)[0]
    return _SPECIAL.sub("", text)


def fenced_blocks(text: str) -> list[tuple[str, str]]:
    """[(tag, body)] for every fenced block; a trailing unclosed block (max_tokens) is included."""
    return [(m.group(1).strip().lower(), m.group(2)) for m in _FENCE.finditer(text)]


def compact(s: str) -> str:
    return "".join(s.split())


def match_header(line: str, header: str) -> int | None:
    """Offset in `line` just past `header`, comparing with whitespace ignored; None if absent."""
    target = compact(header)
    if not target or not compact(line).startswith(target):
        return None
    k = 0
    for i, ch in enumerate(line):
        if ch.isspace():
            continue
        k += 1
        if k == len(target):
            return i + 1
    return None


def choose_block(text: str, tags: tuple[str, ...], header: str | None) -> str:
    blocks = fenced_blocks(text)
    if not blocks:
        if re.fullmatch(r"\s*```[^\n`]*\s*", text):
            return ""
        return text
    if header:
        h = compact(header)
        with_header = [b for _, b in blocks if h in compact(b)]
        if with_header:
            return max(with_header, key=len)
    preferred = [b for t, b in blocks if t in tags or t == ""] or [b for _, b in blocks]
    return max(preferred, key=len)


# ----------------------------------------------------------------- structure
@dataclass
class Located:
    before: str          # answer text preceding the header line
    body: str            # header-line remainder .. end of the target function (inclusive)
    after: str           # answer text following the target function
    container: tuple[str, str] | None = None  # (members before, members after) inside an enclosing class


def _match_close(s: str, open_pos: int, pairs: str = "{}") -> int:
    o, c = pairs
    depth = 0
    for i in range(open_pos, len(s)):
        if s[i] == o:
            depth += 1
        elif s[i] == c:
            depth -= 1
            if depth == 0:
                return i
    return len(s) - 1


def _find_header(code: str, header: str) -> tuple[int, int] | None:
    """(line start offset, offset just past the header) of the first line opening the header."""
    pos = 0
    for line in code.splitlines(keepends=True):
        off = match_header(line, header)
        if off is not None and line[off:].strip() in ("", "{", ":"):
            return pos, pos + off
        pos += len(line)
    return None


def locate_brace(code: str, header: str, lang: str) -> Located | None:
    hit = _find_header(code, header)
    if hit is None:
        return None
    ls, he = hit
    s = scrub_c_like(code, nested_comments=lang == "d", backtick=lang in ("d", "go"))
    ob = s.find("{", he - 1 if code[he - 1:he] == "{" else he)
    if ob == -1:
        return None
    end = _match_close(s, ob)
    # innermost brace pair enclosing the header = container (e.g. Java `class Problem { ... }`)
    stack, container = [], None
    for i, ch in enumerate(s[:ls]):
        if ch == "{":
            stack.append(i)
        elif ch == "}" and stack:
            stack.pop()
    if stack:
        co = stack[-1]
        cc = _match_close(s, co)
        container = (co, cc)
    body = code[he:end + 1]
    if container:
        co, cc = container
        line_after_open = code.find("\n", co) + 1
        return Located(before=code[:code.rfind("\n", 0, co) + 1], body=body, after=code[cc + 1:],
                       container=(code[line_after_open:ls], code[end + 1:cc]))
    return Located(before=code[:ls], body=body, after=code[end + 1:])


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def _indent_end(lines: list[str], i: int, include_end_kw: bool) -> int:
    """Index of the last line of the block opened at lines[i] (by indentation)."""
    base = _indent(lines[i])
    last = i
    for j in range(i + 1, len(lines)):
        t = lines[j]
        if not t.strip():
            continue
        if _indent(t) <= base:
            if include_end_kw and re.match(r"\s*end\b", t):
                return j
            return last
        last = j
    return last


def locate_python(code: str, header: str, name: str) -> Located | None:
    hit = _find_header(code, header)
    if hit is None:
        return None
    ls, he = hit
    lines = code.splitlines(keepends=True)
    hl = code[:ls].count("\n")
    end = None
    try:
        for node in ast.walk(ast.parse(code)):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name and node.lineno == hl + 1:
                end = node.end_lineno - 1
    except SyntaxError:
        pass
    if end is None:
        end = _indent_end(lines, hl, False)
    return Located(before=code[:ls], body=code[he:sum(map(len, lines[:end + 1]))], after="".join(lines[end + 1:]))


def locate_ruby(code: str, header: str) -> Located | None:
    hit = _find_header(code, header)
    if hit is None:
        return None
    ls, he = hit
    lines = code.splitlines(keepends=True)
    hl = code[:ls].count("\n")
    end = _indent_end(lines, hl, True)
    return Located(before=code[:ls], body=code[he:sum(map(len, lines[:end + 1]))], after="".join(lines[end + 1:]))


def locate_racket(code: str, header: str) -> Located | None:
    hit = _find_header(code, header)
    if hit is None:
        return None
    ls, he = hit
    s = scrub_racket(code)
    op = s.find("(", ls)
    end = _match_close(s, op, "()")
    return Located(before=code[:ls], body=code[he:end + 1], after=code[end + 1:])


# ----------------------------------------------------------------- top-level chunks
def chunks_brace(text: str, lang: str) -> list[tuple[str, str]]:
    """Top-level items as (source, comment-free head for classification). Go ends items at
    newlines (ASI); C-family items end at `;` or a closing `}`."""
    s = scrub_c_like(text, nested_comments=lang == "d", backtick=lang in ("d", "go"))
    return [(c, s[a:a + len(c)].strip()) for c, a in _chunk_spans(text, s, lang)]


def _chunk_spans(text: str, s: str, lang: str) -> list[tuple[str, int]]:
    out, start, depth, last_end = [], None, 0, 0
    for i, ch in enumerate(s):
        if start is None:
            if ch.isspace():
                continue
            start = _attach_comments(text, s, s.rfind("\n", 0, i) + 1, last_end)
        if ch in "{([":
            depth += 1
        elif ch in "})]":
            depth = max(0, depth - 1)
        end_here = depth == 0 and (ch in ";}" or (lang == "go" and ch == "\n"))
        if end_here and not (ch == "}" and _continues(s, i + 1)):
            out.append((text[start:i + 1], start))
            start, last_end = None, i + 1
    if start is not None and text[start:].strip():
        out.append((text[start:], start))
    return [(c, a) for c, a in out if s[a:a + len(c)].strip(" \t\n;")]


def _attach_comments(text: str, scrubbed: str, line_start: int, floor: int) -> int:
    """Move a chunk start up over the comment lines directly above it (doc comments)."""
    start = max(line_start, floor)
    while start > floor:
        prev = text.rfind("\n", 0, start - 1) + 1
        if prev < floor or not text[prev:start].strip() or scrubbed[prev:start].strip():
            break
        start = prev
    return start


def _continues(s: str, i: int) -> bool:
    """`} else {`, `} catch`, `};` and similar keep the item open."""
    rest = s[i:].lstrip(" \t")
    return bool(re.match(r"(?:else|catch|finally|while|;)", rest))


def chunks_indent(text: str, cont_re: str = r"(?:(?:end|rescue|ensure|else|elsif|when)\b|[\])}])") -> list[str]:
    """Top-level items by indentation (Python, Ruby); decorators/comments attach to what follows."""
    out, cur = [], []
    pending: list[str] = []
    for line in text.splitlines(keepends=True):
        t = line.strip()
        if not t:
            (cur or pending).append(line)
            continue
        if _indent(line) == 0 and not re.match(cont_re, t):
            if t.startswith(("#", "@")) and not t.startswith("#!"):
                if cur:
                    out.append("".join(cur))
                    cur = []
                pending.append(line)
                continue
            if cur:
                out.append("".join(cur))
            cur = pending + [line]
            pending = []
        else:
            cur.append(line)
    if cur:
        out.append("".join(cur))
    return [c for c in out if c.strip()]


def chunks_racket(text: str) -> list[str]:
    s = scrub_racket(text)
    out, depth, start = [], 0, None
    for i, ch in enumerate(s):
        if ch in "([{":
            if depth == 0:
                start = i
            depth += 1
        elif ch in ")]}" and depth:
            depth -= 1
            if depth == 0 and start is not None:
                out.append(text[start:i + 1])
                start = None
    return out


def python_chunks(text: str) -> list[tuple[str, str, str | None]]:
    """[(source, kind, name)] using ast when the text parses, else indentation chunks."""
    try:
        mod = ast.parse(text)
    except SyntaxError:
        return [(c, "unknown", None) for c in chunks_indent(text, r"[\])}]")]
    lines = text.splitlines(keepends=True)
    out = []
    for node in mod.body:
        lo = min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])]) - 1
        src = "".join(lines[lo:node.end_lineno])
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            out.append((src, "import", None))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.append((src, "def", node.name))
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            tgts = node.targets if isinstance(node, ast.Assign) else [node.target]
            names = [t.id for t in tgts if isinstance(t, ast.Name)]
            out.append((src, "def", names[0] if names else None))
        else:
            out.append((src, "drop", None))
    return out
