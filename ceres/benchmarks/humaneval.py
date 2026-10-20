from __future__ import annotations

from ..registry import benchmarks
from . import _python_native
from ._multipl_e import MultiPLEBenchmark


@benchmarks.register("humaneval")
class HumanEval(MultiPLEBenchmark):
    id = "humaneval"
    dataset_prefix = "humaneval"
    default_reference_kind = "canonical"

    _py_refs: dict[str, str] = {}

    def load(self, language, revision=None, limit=None):
        if language != "python":
            return super().load(language, revision, limit)
        tasks, refs, meta = _python_native.load_humaneval(revision, limit)
        self._py_refs.update(refs)
        return tasks, meta

    def reference_region(self, task, language):
        user = self._user_reference(task, language)
        return user if user is not None else (self._py_refs.get(task.task_id) if language == "python" else None)
