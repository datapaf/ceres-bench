from ..registry import languages
from .base import Language, Plan


@languages.register("ruby")
class Ruby(Language):
    id, display, ext = "ruby", "Ruby", ".rb"
    image = "ceres-ruby:latest"
    toolchain_cmd = ["ruby", "--version"]
    analyzer_script = "analyze_ruby.py"

    def plan(self, program):
        return Plan("solution.rb", None, ["ruby", "solution.rb"])
