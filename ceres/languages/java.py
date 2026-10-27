import re

from ..registry import languages
from . import postprocess as pp
from .base import Language, Plan

JAVATUPLES = "/opt/javatuples/javatuples-1.2.jar"
_MODS = r"(?:(?:public|private|protected|static|final|abstract|synchronized|native|strictfp|default)\s+)*"


@languages.register("java")
class Java(Language):
    id, display, ext = "java", "Java", ".java"
    image = "ceres-java:latest"
    toolchain_cmd = ["java", "-version"]
    analyzer_script = "analyze_java.py"
    balance_style = "c"
    fence_tags = ("java",)

    def plan(self, program):
        # MultiPL-E uses `class Problem`; stdin/stdout programs use `Main` (or whichever class holds main).
        idx = program.find("static void main")
        names = re.findall(r"\bclass\s+(\w+)", program[:idx] if idx >= 0 else program)
        cls = names[-1] if names else "Main"
        # javac requires a public top-level class to live in <Name>.java.
        pub = re.search(r"(?m)^public\s+(?:(?:final|abstract)\s+)*class\s+(\w+)", program)
        src = f"{pub.group(1) if pub else 'Main'}.java"
        # MultiPL-E tests are bare `assert`s (need -ea) and many prompts import org.javatuples.
        return Plan(src, ["javac", "-cp", JAVATUPLES, "-d", "out", src],
                    ["java", "-ea", "-Xshare:auto", "-cp", f"out:{JAVATUPLES}", cls])

    def startup_program(self, program):
        return "public class Main {\n    public static void main(String[] args) {}\n}\n"

    def locate(self, code, header):
        return pp.locate_brace(code, header, "java")

    def items(self, text, member):
        out = []
        for src, head in pp.chunks_brace(text, "java"):
            first = re.sub(r"^\s*(?:@\w+(?:\([^)]*\))?\s*)*", "", head)
            if not member and first.startswith("import"):
                out.append((src, "import", None))
            elif first.startswith("package") or re.search(r"\bstatic\s+void\s+main\s*\(", first.split("{")[0]) or "@Test" in head:
                out.append((src, "drop", None))
            elif m := re.match(rf"{_MODS}(?:class|interface|enum|record)\s+(\w+)", first):
                # a top-level public class would need its own file; nested/package-private is fine
                if not member:
                    src = re.sub(r"(?m)^([ \t]*(?:@\w+(?:\([^)]*\))?\s*)*)public\s+(?=(?:(?:final|abstract|static)\s+)*(?:class|interface|enum|record)\b)",
                                 r"\1", src, count=1)
                out.append((src, "def", m.group(1)))
            elif member and (m := re.match(rf"{_MODS}(?:<[^>]*>\s*)?[\w<>\[\],.? ]+?\s+(\w+)\s*\(", first)):
                out.append((src, "def", m.group(1)))
            elif member and (m := re.match(rf"{_MODS}[\w<>\[\],.? ]+?\s+(\w+)\s*(?:=|;)", first)):
                out.append((src, "def", m.group(1)))
            else:
                out.append((src, "drop", None))
        return out

    def defined_names(self, scaffold):
        return set(re.findall(r"\b(\w+)\s*\([^;{]*\)\s*(?:throws[^{]*)?\{", scaffold)) | set(re.findall(r"\bclass\s+(\w+)", scaffold))

    def inject_imports(self, prefix, imports, kept, answer):
        have = set(re.findall(r"(?m)^\s*import\s+([^;]+);", prefix))
        new = [f"import {m};" for c in imports for m in re.findall(r"import\s+([^;]+);", c) if m.strip() not in have]
        new = list(dict.fromkeys(new))
        if not new:
            return prefix
        last = list(re.finditer(r"(?m)^\s*import\s+[^;]+;[^\n]*\n", prefix))
        i = last[-1].end() if last else (m.end() if (m := re.search(r"(?m)^package[^\n]*\n", prefix)) else 0)
        return prefix[:i] + "".join(l + "\n" for l in new) + prefix[i:]
