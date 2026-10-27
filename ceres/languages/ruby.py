import re

from ..registry import languages
from . import postprocess as pp
from .base import Language, Plan


@languages.register("ruby")
class Ruby(Language):
    id, display, ext = "ruby", "Ruby", ".rb"
    image = "ceres-ruby:latest"
    toolchain_cmd = ["ruby", "--version"]
    analyzer_script = "analyze_ruby.py"
    fence_tags = ("ruby", "rb")
    closer = None

    def plan(self, program):
        return Plan("solution.rb", None, ["ruby", "solution.rb"])

    def startup_program(self, program):
        return "".join(re.findall(r"(?m)^require(?:_relative)?\s.*\n", program))

    def target_name(self, header):
        m = re.match(r"\s*def\s+(?:self\.)?([\w?!=]+)", header)
        return m.group(1) if m else None

    def locate(self, code, header):
        return pp.locate_ruby(code, header)

    def items(self, text, member):
        out = []
        for src in pp.chunks_indent(text):
            body = "\n".join(l for l in src.splitlines() if not l.lstrip().startswith("#"))
            first = body.lstrip()
            if m := re.match(r"require(?:_relative)?\s+['\"]([^'\"]+)", first):
                kind = "drop" if m.group(1) in ("test/unit", "minitest/autorun", "minitest") else "import"
                out.append((src, kind, None))
            elif m := re.match(r"def\s+(?:self\.)?([\w?!=]+)", first):
                out.append((src, "def", m.group(1)))
            elif m := re.match(r"(?:class|module)\s+(\w+)(.*)", first):
                test = "Test" in m.group(2) or m.group(1).startswith("Test")
                out.append((src, "drop" if test else "def", m.group(1)))
            elif m := re.match(r"([A-Z]\w*)\s*=", first):
                out.append((src, "def", m.group(1)))
            else:
                out.append((src, "drop", None))
        return out

    def defined_names(self, scaffold):
        return set(re.findall(r"(?m)^\s*def\s+(?:self\.)?([\w?!=]+)", scaffold))
