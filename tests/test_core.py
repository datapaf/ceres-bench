import pytest

from ceres import config, registry
from ceres.benchmarks.base import pass_at_k
from ceres.languages.assets import cc
from ceres.pipeline import summarize_measurement
from ceres.score import compute
from ceres.stats import describe


def base_cfg(**kw):
    d = {"run_id": "t", "endpoints": [{"id": "e", "type": "openai_compatible", "model": "m", "base_url": "http://x"}],
         "benchmarks": ["humaneval"], "languages": ["python"], "repeats_per_solution": 5}
    d.update(kw)
    return d


def test_pass_at_k():
    assert pass_at_k(10, 0, 1) == 0
    assert pass_at_k(10, 10, 5) == 1
    assert pass_at_k(10, 5, 1) == pytest.approx(0.5)
    assert pass_at_k(5, 1, 5) == 1.0


def test_incompatible_pairs_fail_with_all_reasons():
    cfg = config.parse(base_cfg(benchmarks=["swebench", "humaneval"], languages=["racket", "d", "python"]))
    with pytest.raises(config.ConfigError) as e:
        config.validate_matrix(cfg)
    msg = str(e.value)
    assert "swebench + racket" in msg and "swebench + d" in msg and "humaneval" not in msg.replace("humaneval)", "")


def test_config_rules():
    with pytest.raises(config.ConfigError):
        config.parse(base_cfg(normalization="baseline_model"))
    with pytest.raises(config.ConfigError):
        config.parse(base_cfg(repeats_per_solution=2))
    with pytest.raises(config.ConfigError):
        config.parse(base_cfg(endpoints=[{"id": "e", "type": "openai_compatible", "model": "m", "api_key": "sk-secret"}]))


def test_worked_example_from_spec():
    r = compute(normalization="reference_solution", C=0.781, n_correct=1286,
                values={"wall_time_ms": 37, "peak_rss_mb": 9.0, "cognitive_complexity": 5, "violations_per_100_loc": 11.8},
                refs={"wall_time_ms": 34, "peak_rss_mb": 8.6, "cognitive_complexity": 4, "violations_per_100_loc": 6.0},
                readability_metric="cognitive_complexity", score_cfg={"sub_score_cap": 1.25, "min_cohort_n": 10}, normalizer_revision="x", min_n=10)
    assert r["S_E"] == pytest.approx(0.967, abs=1e-3)
    assert r["S_R"] == pytest.approx(0.889, abs=1e-3)
    assert r["S_S"] == pytest.approx(0.674, abs=1e-3)
    assert r["ceres_score"] == pytest.approx(0.651, abs=2e-3)


def test_score_null_cases():
    kw = dict(C=0.5, values={}, refs={}, readability_metric="cognitive_complexity", score_cfg={}, normalizer_revision=None)
    assert compute(normalization="none", n_correct=5, **kw)["reason"] == "normalization_disabled"
    assert compute(normalization="reference_solution", n_correct=5, **kw)["ceres_score"] is None
    full = dict(values={"wall_time_ms": 1, "peak_rss_mb": 1, "cognitive_complexity": 1, "violations_per_100_loc": 1},
                refs={"wall_time_ms": 1, "peak_rss_mb": 1, "cognitive_complexity": 1, "violations_per_100_loc": 1})
    r = compute(normalization="reference_solution", C=0.5, n_correct=3, readability_metric="cognitive_complexity",
                score_cfg={"min_cohort_n": 10}, normalizer_revision="r", min_n=10, **full)
    assert r["ceres_score"] is None and r["Q"] == pytest.approx(1.0) and r["C"] == 0.5


def test_describe_null_when_empty():
    assert describe([None, None]) == {"mean": None, "median": None, "std": None, "n": 0}


def test_registries_discover_plugins():
    assert set(registry.languages.keys()) == {"python", "java", "rust", "ruby", "racket", "d"}
    assert {"humaneval", "mbpp", "livecodebench", "swebench"} <= set(registry.benchmarks.keys())
    assert "openai_compatible" in registry.providers.keys()
    assert registry.languages.get("racket").readability_metric == "max_paren_nesting_depth"


JAVA = """class Problem {
    public static int f(int n) {
        int s = 0;
        for (int i = 0; i < n; i++) {
            if (i % 2 == 0 && i > 3) {
                s += i;
            } else {
                s -= 1;
            }
        }
        return s;
    }
}
"""


def test_brace_cc_sonar_style():
    (f,) = cc.brace_cc(JAVA, "java")
    # for +1, if +2 (nesting 1), && +1, else +1
    assert f["cc"] == 5 and f["name"] == "f" and f["start"] == 2


def test_ruby_cc():
    src = "def f(n)\n  s = 0\n  n.times do |i|\n    if i > 2 && i < 5\n      s += i\n    else\n      s -= 1\n    end\n  end\n  s\nend\n"
    (f,) = cc.ruby_cc(src)
    assert f["cc"] == 1 + 1 + 1 and f["end"] == 11


def test_racket_depth():
    (f,) = cc.racket_depth("(define (f x)\n  (if (> x 0)\n      (+ (* x 2) 1)\n      0))\n")
    assert f["depth"] == 4 and f["name"] == "f"


def test_balance():
    assert cc.unbalanced_closers("class A { void f() { if (x) {", "c") == "}}}"
    assert cc.unbalanced_closers('(define (f x) (+ x "(" 1', "racket") == "))"


def test_assemble_and_region():
    from ceres.benchmarks.base import Task
    py = registry.languages.get("python")()
    t = Task("t", "def f(x):\n    \"\"\"d\"\"\"\n", "\n\nassert f(1) == 2\n", "", "", ["\ndef ", "\nassert"])
    a = py.assemble(t, "```python\n    return x + 1\n\ndef g(): pass\n```")
    assert a["program"].startswith("def f(x):") and "def g" not in a["program"]
    assert a["region"] == [3, 3]
    assert py.assemble(t, "   ")["error"] == "empty_generation"
    echoed = py.assemble(t, "```python\ndef f(x):\n    \"\"\"d\"\"\"\n    return x + 1\n```")
    assert echoed["program"].count("def f") == 1


def test_summarize_analysis_discards_scaffold_lint_and_null_is_not_zero():
    py = registry.languages.get("python")()
    prog = "def f(x):\n    return x\n"
    raw = {"functions": [{"name": "f", "start": 1, "end": 2, "cc": 3}], "lint": [{"line": 1, "rule": "E1"}, {"line": 2, "rule": "E2"}]}
    s = py.summarize_analysis(raw, prog, [2, 2])
    assert s["cognitive_complexity"] == 3 and s["linter_score"] == 1 and s["violations_per_100_loc"] == 100.0
    assert py.summarize_analysis({"functions": None, "lint": None}, prog, [2, 2])["cognitive_complexity"] is None


def run(exit_=0, timed=False, h="a", passed=True):
    return {"wall_ms": 10.0, "peak_rss_mb": 5.0, "cpu_user_ms": 1.0, "cpu_sys_ms": 1.0, "exit": exit_,
            "timed_out": timed, "out_hash": h, "passed": passed}


def test_measurement_nulls():
    ok = summarize_measurement({"build": {"ok": True}, "runs": [run() for _ in range(5)]}, 5)
    assert ok["wall_time_ms"] == 10.0
    assert summarize_measurement({"build": {"ok": True}, "runs": [run(timed=True)]}, 5)["wall_time_ms"] is None
    nd = [run(h="a"), run(h="b"), run(), run(), run()]
    assert summarize_measurement({"build": {"ok": True}, "runs": nd}, 5)["reason"] == "nondeterministic"
    assert summarize_measurement({"build": {"ok": False}, "runs": []}, 5)["wall_time_ms"] is None
