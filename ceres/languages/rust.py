from ..registry import languages
from .base import Language, Plan


@languages.register("rust")
class Rust(Language):
    id, display, ext = "rust", "Rust", ".rs"
    image = "ceres-rust:latest"
    toolchain_cmd = ["rustc", "--version"]
    analyzer_script = "analyze_rust.py"
    balance_style = "c"

    def plan(self, program):
        return Plan("solution.rs", ["rustc", "--edition", "2021", "-O", "-o", "prog", "solution.rs"], ["./prog"])
