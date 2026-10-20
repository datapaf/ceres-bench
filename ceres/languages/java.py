import re

from ..registry import languages
from .base import Language, Plan


@languages.register("java")
class Java(Language):
    id, display, ext = "java", "Java", ".java"
    image = "ceres-java:latest"
    toolchain_cmd = ["java", "-version"]
    analyzer_script = "analyze_java.py"
    balance_style = "c"

    def plan(self, program):
        # MultiPL-E uses `class Problem`; stdin/stdout programs use `Main` (or whichever class holds main).
        idx = program.find("static void main")
        names = re.findall(r"\bclass\s+(\w+)", program[:idx] if idx >= 0 else program)
        cls = names[-1] if names else "Main"
        return Plan("Main.java", ["javac", "-d", "out", "Main.java"], ["java", "-Xshare:auto", "-cp", "out", cls])
