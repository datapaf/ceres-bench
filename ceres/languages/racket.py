from ..registry import languages
from .base import Language, Plan


@languages.register("racket")
class Racket(Language):
    id, display, ext = "racket", "Racket", ".rkt"
    image = "ceres-racket:latest"
    toolchain_cmd = ["racket", "--version"]
    analyzer_script = "analyze_racket.py"
    # R4/I4: cognitive complexity does not exist for Racket; nesting depth is reported separately.
    readability_metric = "max_paren_nesting_depth"
    balance_style = "racket"

    def plan(self, program):
        return Plan("solution.rkt", None, ["racket", "solution.rkt"])
