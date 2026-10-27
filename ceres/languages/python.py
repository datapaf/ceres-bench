import re

from ..registry import languages
from . import postprocess as pp
from .base import Language, Plan


@languages.register("python")
class Python(Language):
    id, display, ext = "python", "Python", ".py"
    image = "ceres-python:latest"
    toolchain_cmd = ["python3", "--version"]
    analyzer_script = "analyze_python.py"
    default_stop_tokens = []
    header_re = r"\s*(?:async\s+)?def\s"  # the prefix ends with the docstring, not the header
    fence_tags = ("python", "py", "python3")
    closer = None

    def plan(self, program):
        return Plan("solution.py", None, ["python3", "solution.py"])

    def startup_program(self, program):
        return "pass\n"

    def locate(self, code, header):
        return pp.locate_python(code, header, self.target_name(header))

    def items(self, text, member):
        out = []
        for src, kind, name in pp.python_chunks(text):
            if kind == "def" and name and (name == "check" or name.startswith("test")):
                kind = "drop"
            out.append((src, kind if kind != "unknown" else "drop", name))
        return out

    def defined_names(self, scaffold):
        return set(re.findall(r"(?m)^\s*(?:async\s+)?(?:def|class)\s+(\w+)", scaffold))
