import re

from ..registry import languages
from . import postprocess as pp
from .base import Language, Plan


@languages.register("racket")
class Racket(Language):
    id, display, ext = "racket", "Racket", ".rkt"
    image = "ceres-racket:latest"
    toolchain_cmd = ["racket", "--version"]
    analyzer_script = "analyze_racket.py"
    # R4/I4: cognitive complexity does not exist for Racket; nesting depth is reported separately.
    readability_metric = "max_paren_nesting_depth"
    balance_style = "racket"
    fence_tags = ("racket", "rkt", "scheme", "lisp")
    closer = None

    def plan(self, program):
        # rackunit checks outside a test-case print FAILURE to stderr but still exit 0.
        # Compile ahead of the runs: otherwise every run re-expands the module (tests included), and that
        # cost, which grows with the number of checks, is not in the start-up program and lands in cpu_time_ms.
        return Plan("solution.rkt", ["raco", "make", "solution.rkt"], ["racket", "solution.rkt"], fail_on_stderr=True)

    def startup_program(self, program):
        return "#lang racket\n" + "".join(re.findall(r"(?m)^\(require\s[^\n]*\)\n", program))

    def target_name(self, header):
        m = re.match(r"\s*\(define\s+\(\s*([^\s()]+)", header)
        return m.group(1) if m else None

    def locate(self, code, header):
        return pp.locate_racket(code, header)

    def items(self, text, member):
        out = []
        for src in pp.chunks_racket(text):
            if m := re.match(r"\(\s*require\b(.*)", src, re.S):
                out.append((src, "drop" if "rackunit" in m.group(1) else "import", None))
            elif m := re.match(r"\(\s*define(?:-values|-syntax-rule|-syntax)?\s+\(?\s*([^\s()]+)", src):
                out.append((src, "def", m.group(1)))
            elif m := re.match(r"\(\s*(?:struct|define-struct)\s+([^\s()]+)", src):
                out.append((src, "def", m.group(1)))
            else:
                out.append((src, "drop", None))
        return out

    def defined_names(self, scaffold):
        return set(re.findall(r"\(define\s+\(?\s*([^\s()]+)", scaffold))
