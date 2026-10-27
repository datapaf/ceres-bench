from __future__ import annotations

from ..registry import benchmarks
from . import _python_native
from ._multipl_e import MultiPLEBenchmark


@benchmarks.register("humaneval")
class HumanEval(MultiPLEBenchmark):
    id = "humaneval"
    dataset_prefix = "humaneval"

    def load(self, language, revision=None, limit=None):
        if language != "python":
            return super().load(language, revision, limit)
        return _python_native.load_humaneval(revision, limit)
