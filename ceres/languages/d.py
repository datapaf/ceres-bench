from ..registry import languages
from .base import Language, Plan


@languages.register("d")
class D(Language):
    id, display, ext = "d", "D", ".d"
    image = "ceres-d:latest"
    toolchain_cmd = ["ldc2", "--version"]
    analyzer_script = "analyze_d.py"
    balance_style = "d"

    def plan(self, program):
        return Plan("solution.d", ["ldc2", "-unittest", "-of=prog", "solution.d"], ["./prog"])
