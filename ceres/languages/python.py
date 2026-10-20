from ..registry import languages
from .base import Language, Plan


@languages.register("python")
class Python(Language):
    id, display, ext = "python", "Python", ".py"
    image = "ceres-python:latest"
    toolchain_cmd = ["python3", "--version"]
    analyzer_script = "analyze_python.py"
    default_stop_tokens = []

    def plan(self, program):
        return Plan("solution.py", None, ["python3", "solution.py"])
