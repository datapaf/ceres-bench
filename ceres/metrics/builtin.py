from __future__ import annotations

from ..registry import metrics
from .base import Metric


def _mk(name, group, unit, getter, languages=None, doc=""):
    cls = type(name, (Metric,), {
        "name": name, "group": group, "unit": unit, "languages": languages, "__doc__": doc,
        "extract": lambda self, sol: getter(sol),
    })
    return metrics.register(name)(cls)


def _m(key):
    return lambda sol: (sol.get("measure") or {}).get(key)


def _a(key):
    return lambda sol: (sol.get("analysis") or {}).get(key)


_mk("cpu_time_ms", "efficiency", "ms", _m("cpu_time_ms"),
    doc="Median user+sys CPU time minus the runtime/test-framework start-up cost (scored).")
_mk("extra_rss_mb", "efficiency", "mb", _m("extra_rss_mb"),
    doc="Median peak RSS above that of an empty program on the same runtime (scored).")
_mk("wall_time_ms", "efficiency", "ms", _m("wall_time_ms"), doc="Median wall time over repeats, incl. start-up.")
_mk("peak_rss_mb", "efficiency", "mb", _m("peak_rss_mb"), doc="Median peak RSS of the process tree, incl. runtime.")
_mk("cpu_user_ms", "efficiency", "ms", _m("cpu_user_ms"))
_mk("cpu_sys_ms", "efficiency", "ms", _m("cpu_sys_ms"))
_mk("cognitive_complexity", "readability", "score", _a("cognitive_complexity"),
    languages=("python", "java", "go", "rust", "ruby", "d"))
_mk("max_paren_nesting_depth", "readability", "depth", _a("max_paren_nesting_depth"), languages=("racket",))
_mk("loc", "readability", "lines", _a("loc"))
_mk("linter_score", "style", "violations", _a("linter_score"))
_mk("violations_per_100_loc", "style", "violations/100loc", _a("violations_per_100_loc"))
