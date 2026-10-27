import re

from ..registry import languages
from . import postprocess as pp
from .base import Language, Plan

_ATTRS = r"(?:#!?\[[^\]]*\]\s*)*"


@languages.register("rust")
class Rust(Language):
    id, display, ext = "rust", "Rust", ".rs"
    image = "ceres-rust:latest"
    toolchain_cmd = ["rustc", "--version"]
    analyzer_script = "analyze_rust.py"
    balance_style = "c"
    fence_tags = ("rust", "rs")

    def plan(self, program):
        return Plan("solution.rs", ["rustc", "--edition", "2021", "-O", "-o", "prog", "solution.rs"], ["./prog"])

    def startup_program(self, program):
        return "fn main() {}\n"

    def locate(self, code, header):
        return pp.locate_brace(code, header, "rust")

    def items(self, text, member):
        out = []
        for src, head in pp.chunks_brace(text, "rust"):
            first = re.sub(rf"^\s*{_ATTRS}", "", head)
            if re.search(r"#\[(?:cfg\(test\)|test)\]", head) or re.match(r"(?:pub\s+)?mod\s+tests?\b", first):
                out.append((src, "drop", None))
            elif re.match(r"(?:pub(?:\([^)]*\))?\s+)?use\b", first):
                out.append((src, "import", None))  # `use` is legal anywhere at module level
            elif m := re.match(r"(?:pub(?:\([^)]*\))?\s+)?(?:(?:async|const|unsafe|extern\s+\"\w+\")\s+)*fn\s+(\w+)", first):
                out.append((src, "drop" if m.group(1) == "main" else "def", m.group(1)))
            elif m := re.match(r"(?:pub(?:\([^)]*\))?\s+)?(?:struct|enum|trait|type|const|static|union|mod)\s+(?:mut\s+)?(\w+)", first):
                out.append((src, "def", m.group(1)))
            elif re.match(r"(?:unsafe\s+)?impl\b", first):
                out.append((src, "def", None))
            else:
                out.append((src, "drop", None))
        return out

    def defined_names(self, scaffold):
        return set(re.findall(r"\b(?:fn|struct|enum|trait|type)\s+(\w+)", scaffold))
