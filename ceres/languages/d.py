import re

from ..registry import languages
from . import postprocess as pp
from .base import Language, Plan


@languages.register("d")
class D(Language):
    id, display, ext = "d", "D", ".d"
    image = "ceres-d:latest"
    toolchain_cmd = ["ldc2", "--version"]
    analyzer_script = "analyze_d.py"
    balance_style = "d"
    fence_tags = ("d", "dlang")

    def plan(self, program):
        return Plan("solution.d", ["ldc2", "-unittest", "-of=prog", "solution.d"], ["./prog"])

    def startup_program(self, program):
        return "void main() {}\n"

    def locate(self, code, header):
        return pp.locate_brace(code, header, "d")

    def items(self, text, member):
        out = []
        for src, head in pp.chunks_brace(text, "d"):
            first = re.sub(r"^\s*(?:@\w+\s*)*", "", head)
            line = first.split("\n", 1)[0]
            if re.match(r"(?:(?:public|private|static)\s+)*import\b", first):
                out.append((src, "import", None))  # module-level imports are order independent
            elif re.match(r"(?:module|unittest)\b", first) or re.search(r"\bmain\s*\(", line):
                out.append((src, "drop", None))
            elif m := re.match(r"(?:(?:public|private|static|final)\s+)*(?:struct|class|enum|alias|union|interface|template)\s+(\w+)", first):
                out.append((src, "def", m.group(1)))
            elif "{" in head and (m := re.search(r"(\w+)\s*(?:\([^()]*\))?\s*\([^;{]*\)\s*(?:[\w@]+\s*)*\{", first)):
                out.append((src, "def", m.group(1)))
            elif m := re.match(r"(?:(?:enum|immutable|const|static|auto|shared|__gshared)\s+)+(?:[\w\[\]!]+\s+)?(\w+)\s*=", first):
                out.append((src, "def", m.group(1)))
            else:
                out.append((src, "drop", None))
        return out

    def defined_names(self, scaffold):
        return set(re.findall(r"(?m)^[\w\[\]!(). ,*]*?\b(\w+)\s*\([^;{}]*\)\s*$", scaffold))
