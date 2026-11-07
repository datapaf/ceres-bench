import math

import pytest

from ceres import config, registry
from ceres.benchmarks.base import pass_at_k
from ceres.compare import compare_cell
from ceres.languages.assets import cc
from ceres.pipeline import censor_timeout, net_of_startup, summarize_measurement
from ceres.score import cell_ratios, compute, compute_absolute, solution_quality, task_ratios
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
        config.parse(base_cfg(endpoints=[{"id": "e", "type": "openai_compatible", "model": "m", "api_key": "placeholder"}]))


def test_worked_example_from_spec():
    # per-task ratios already reduced to a cell geometric mean (SPEC §6 example)
    ratios = {"cpu_time_ms": 1.10, "extra_rss_mb": 0.90, "cognitive_complexity": 1.20, "violations_per_100_loc": 1.80}
    r = compute(normalization="baseline_model", C=0.781, n_correct=1286, ratios=ratios,
                readability_metric="cognitive_complexity", score_cfg={"sub_score_cap": 1.25}, normalizer_revision="x", min_n=10)
    assert r["S_E"] == pytest.approx((2 / 2.1 + 2 / 1.9) / 2)
    assert r["S_R"] == pytest.approx(2 / 2.2) and r["S_S"] == pytest.approx(2 / 2.8)
    q = (r["S_E"] * r["S_R"] * r["S_S"]) ** (1 / 3)
    assert r["Q"] == pytest.approx(q) and r["ceres_score"] == pytest.approx(0.781 * q)


def test_zero_counts_are_scored_with_smoothing():
    """Clean lint / branch-free code / no extra memory (0) on both sides is a tie, not a null."""
    zero = {"cpu_time_ms": 0, "extra_rss_mb": 0, "cognitive_complexity": 0, "violations_per_100_loc": 0}
    tr = task_ratios(zero, zero, "cognitive_complexity")
    assert all(v == pytest.approx(1.0) for v in tr.values())
    assert task_ratios({**zero, "violations_per_100_loc": 5}, zero, "cognitive_complexity")["violations_per_100_loc"] == 6
    assert task_ratios(zero, None, "cognitive_complexity")["cpu_time_ms"] is None


def test_cell_ratio_pairs_tasks():
    """A model that solves only the cheap task must not look better than a baseline that also solved a hard one."""
    rm = "cognitive_complexity"
    easy = task_ratios({"cognitive_complexity": 1}, {"cognitive_complexity": 1}, rm)
    hard_missing = task_ratios({}, {"cognitive_complexity": 30}, rm)
    ratios, n = cell_ratios([easy, hard_missing], rm)
    assert ratios["cognitive_complexity"] == pytest.approx(1.0) and n["cognitive_complexity"] == 1
    ratios, _ = cell_ratios([{"cognitive_complexity": 2.0}, {"cognitive_complexity": 0.5}], rm)
    assert ratios["cognitive_complexity"] == pytest.approx(1.0)       # geometric, not arithmetic, mean


def test_score_null_cases():
    kw = dict(C=0.5, readability_metric="cognitive_complexity", score_cfg={}, normalizer_revision=None)
    assert compute(normalization="none", n_correct=5, ratios={}, **kw)["reason"] == "normalization_disabled"
    r = compute(normalization="baseline_model", n_correct=5, ratios={}, **kw)
    assert r["ceres_score"] is None and r["reason"] == "missing_inputs"
    ones = {m: 1.0 for m in ("cpu_time_ms", "extra_rss_mb", "cognitive_complexity", "violations_per_100_loc")}
    r = compute(normalization="baseline_model", n_correct=3, ratios=ones, min_n=10,
                **{**kw, "score_cfg": {"min_cohort_n": 10}, "normalizer_revision": "r"})
    assert r["ceres_score"] is None and r["Q"] == pytest.approx(1.0) and r["C"] == 0.5


def test_absolute_score():
    rm, cfg = "cognitive_complexity", {}
    perfect = solution_quality({"cpu_time_ms": 0, "extra_rss_mb": 0, "cognitive_complexity": 0, "violations_per_100_loc": 0}, rm, cfg)
    assert perfect["q"] == 1.0
    at_scale = solution_quality({"cpu_time_ms": 100, "extra_rss_mb": 32, "cognitive_complexity": 15, "violations_per_100_loc": 10}, rm, cfg)
    assert at_scale["q"] == pytest.approx(0.5) and not at_scale["partial"]
    # 2 tasks x 2 samples: task 1 both correct (q=1, q=.5), task 2 one correct (q=1)
    r = compute_absolute(C=0.75, per_task=[[perfect, at_scale], [perfect, None]], n_correct=3, score_cfg=cfg)
    P = (0.75 + 0.5) / 2
    assert r["quality_weighted_pass"] == pytest.approx(P) and r["ceres_score"] == pytest.approx(-math.log(P))
    assert r["penalty_correctness"] + r["penalty_quality"] == pytest.approx(r["ceres_score"])
    assert r["Q"] == pytest.approx(P / 0.75) and r["lower_is_better"]
    # solving one more task, however badly, always lowers (improves) the score
    awful = solution_quality({"cpu_time_ms": 1e5, "extra_rss_mb": 1e3, "cognitive_complexity": 200, "violations_per_100_loc": 300}, rm, cfg)
    r2 = compute_absolute(C=1.0, per_task=[[perfect, at_scale], [perfect, awful]], n_correct=4, score_cfg=cfg)
    assert r2["ceres_score"] < r["ceres_score"]
    assert compute_absolute(C=0.0, per_task=[[None]], n_correct=0, score_cfg=cfg)["reason"] == "no_correct_solution"
    # unmeasured efficiency -> q from the remaining groups, flagged as partial
    part = solution_quality({"cognitive_complexity": 0, "violations_per_100_loc": 0}, rm, cfg)
    assert part["q"] == 1.0 and part["partial"]


def test_compare_cell_scores_models_on_common_tasks():
    def e(q, cc=0.0):
        solved = q is not None
        return {"pass@1": 1.0 if solved else 0.0, "q": q, "S_E": q, "S_R": q, "S_S": q,
                "raw": {"cognitive_complexity": cc} if solved else {}}
    # weak solves only the easy task (q=.95) -> higher own-cohort q, lower q on the shared task
    tasks = [f"t{i}" for i in range(40)]
    strong = {t: e(0.9, cc=5) for t in tasks}
    weak = {t: e(0.8 if i < 35 else None) for i, t in enumerate(tasks)}
    weak.update({"t39": e(0.95)})
    res = compare_cell({"strong": strong, "weak": weak}, n_boot=200)
    assert res["n_common"] == 36 and res["reliable"]
    rows = {r["model"]: r for r in res["models"]}
    assert rows["strong"]["q_common"] == pytest.approx(0.9)
    assert rows["weak"]["q_common"] < rows["strong"]["q_common"]
    assert rows["weak"]["pass@1_lo"] <= rows["weak"]["pass@1"] <= rows["weak"]["pass@1_hi"]
    (pair,) = res["pairs"]
    assert pair["delta_q"] > 0 and pair["significant"]
    (disc,) = res["discrimination"]
    assert disc["metric"] == "cognitive_complexity" and disc["share_tasks_spread_gt_k"] == 1.0
    small = compare_cell({"a": {t: e(0.9) for t in tasks[:5]}, "b": {t: e(0.5) for t in tasks[:5]}}, n_boot=50)
    assert not small["reliable"] and not small["pairs"][0]["significant"]


def test_timeout_is_censored_not_dropped():
    timed_out = {**summarize_measurement({"build": {"ok": True}, "runs": [
        {"wall_ms": 45000, "peak_rss_mb": 300.0, "cpu_user_ms": 44000, "cpu_sys_ms": 900, "exit": -9,
         "timed_out": True, "out_hash": "x", "passed": False}]}, 5)}
    assert timed_out["reason"] == "timeout" and timed_out.get("cpu_time_ms") is None
    c = censor_timeout(timed_out, {"peak_rss_mb": 100.0}, 45)
    assert c == {"cpu_time_ms": 45000.0, "extra_rss_mb": 200.0, "censored": True}
    assert censor_timeout({"reason": None, "cpu_time_ms": 3.0}, {"peak_rss_mb": 1.0}, 45) == {}


def test_evalperf_signatures_and_input_fit():
    from ceres.benchmarks import _evalperf_drivers as d
    name, ftype, types = d.go_signature("func f(a, b int, c []map[string]float64, x interface{}) []int {")
    assert name == "f" and ftype == "func(a, b int, c []map[string]float64, x interface{}) []int"
    assert types == [("int",), ("int",), ("list", ("map", ("str",), ("float",))), ("any",)]
    name, types = d.d_signature("Tuple!(long, long)[] g(Tuple!(string, long)[] xs, Nullable!(long[string]) m, float[][] grid) ")
    assert name == "g"
    assert types == [("list", ("tuple", [("str",), ("int",)])), ("opt", ("map", ("str",), ("int",))),
                     ("list", ("list", ("float",)))]
    assert d.fits_call([[[["a", 1]], None, [[1, 2.5]]]], types)
    assert not d.fits_call([[[["a", 1, 2]], None, []]], types)          # tuple arity
    assert not d.fits_call([[2**63], ], [("int",)])                      # beyond int64
    assert d.fits_call([[{"3": 1}]], [("map", ("int",), ("int",))])
    assert not d.fits_call([[{"x": 1}]], [("map", ("int",), ("int",))])
    with pytest.raises(d.Unsupported):
        d.go_type("chan int")


def test_evalplus_cases_translation():
    from ceres.benchmarks import _evalplus_cases as pc
    src = ("inputs = [[[1, 2], 0.5], [[3], 1.0], [[1], {2, 1}]]\nresults = [True, False, {1, 2}]\n"
           "for i, (inp, exp) in enumerate(zip(inputs, results)):\n    assertion(f(*inp), exp, 0)\n")
    p = pc.parse(src)
    assert p["inputs"][0] == [[1, 2], 0.5] and p["atol"] == 0.0
    assert pc.parse("results = [1]\nassertion(f(*inp), ref_func(*inp), 0)") is None
    out, dropped = pc.cases(p, "go", [("list", ("int",)), ("float",)], ("bool",))
    assert out == [[[[1, 2], 0.5], True, 0.0, False], [[[3], 1.0], False, 0.0, False]] and dropped == 1
    out, dropped = pc.cases(p, "d", [("list", ("int",)), ("float",)], ("bool",), float32=True)
    assert len(out) == 2                                                 # 0.5 and 1.0 are exact in float32
    q = {"inputs": [[[1, 2], 0.1], [[1, -1], 0.5]], "results": [True, True], "atol": 0.0, "unordered": False}
    assert pc.cases(q, "d", [("list", ("int",)), ("float",)], ("bool",), float32=True)[1] == 1
    assert pc.cases(q, "go", [("list", ("int",)), ("float",)], ("bool",), py_negative_index=True)[1] == 1
    r = {"inputs": [[[1, 3], [True]], [["a", "b"]], [[1, None]], [[False]]], "results": [True, 2, True, False],
         "atol": 0.0, "unordered": False}
    out, _ = pc.cases(r, "racket", None, None, allowed_kinds=pc.racket_kinds('(check-equal? (f (list 1 2)) #t)'))
    assert out == [[[[1, None]], True, 0.0, False]]                      # bool/int mix, strings, False vs None
    assert pc.racket_kinds('(f "a" 1.5 #f)') == {"str", "float", "bool"}


def test_startup_is_subtracted():
    m = {"cpu_total_ms": 130.0, "peak_rss_mb": 40.0}
    base = {"cpu_total_ms": 30.0, "peak_rss_mb": 35.0, "reason": None}
    out = net_of_startup(m, base, runs=3)
    assert out["cpu_time_ms"] == pytest.approx(40.0) and out["extra_rss_mb"] == pytest.approx(5.0)
    assert net_of_startup({"cpu_total_ms": 10.0, "peak_rss_mb": 1.0}, base, 1)["cpu_time_ms"] == 0.0
    assert net_of_startup(m, {"cpu_total_ms": None, "peak_rss_mb": None}, 1)["cpu_time_ms"] is None


def test_describe_null_when_empty():
    assert describe([None, None]) == {"mean": None, "median": None, "std": None, "n": 0}


def test_registries_discover_plugins():
    assert set(registry.languages.keys()) == {"python", "java", "go", "rust", "ruby", "racket", "d"}
    assert {"humaneval", "mbpp", "livecodebench", "swebench", "evalperf"} <= set(registry.benchmarks.keys())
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


GO = """package p

func f(n int) int {
        s := 0
        for i := 0; i < n; i++ {
                if i%2 == 0 && i > 3 {
                        s += i
                } else {
                        s -= 1
                }
        }
        return s
}
"""


def test_go_brace_cc():
    (f,) = cc.brace_cc(GO, "go")
    assert f["cc"] == 5 and f["name"] == "f" and f["start"] == 3
    assert cc.unbalanced_closers("func f() { if x {", "go") == "}}"


def test_ruby_cc():
    src = "def f(n)\n  s = 0\n  n.times do |i|\n    if i > 2 && i < 5\n      s += i\n    else\n      s -= 1\n    end\n  end\n  s\nend\n"
    (f,) = cc.ruby_cc(src)
    assert f["cc"] == 1 + 1 + 1 and f["end"] == 11


def test_brace_cc_braceless_control():
    """`for (..) for (..) if (..) stmt;` and braceless else chains share one terminator."""
    java = ("class A {\n int f(int[] a) {\n  for (int i=0;i<a.length;i++)\n   for (int j=i+1;j<a.length;j++)\n"
            "    if (a[i]==a[j]) return 1;\n  return 0;\n }\n}\n")
    assert sum(f["cc"] for f in cc.brace_cc(java, "java")) == 6
    d = "int f(int x) {\n if (x > 0)\n  return 1;\n else if (x < 0)\n  return -1;\n else\n  return 0;\n}\n"
    assert sum(f["cc"] for f in cc.brace_cc(d, "d")) == 3
    do = "class A {\n int f(int x) {\n  do { x--; } while (x > 0);\n  return x;\n }\n}\n"
    assert sum(f["cc"] for f in cc.brace_cc(do, "java")) == 1


def test_brace_cc_go_empty_type_literals():
    """`interface{}` / `struct{}` in a result type must not be taken for the function body."""
    go = ("func f(xs []int) []interface{} {\n\tseen := map[int]struct{}{}\n\tfor _, x := range xs {\n"
          "\t\tif x > 0 { seen[x] = struct{}{} }\n\t}\n\treturn []interface{}{len(seen)}\n}\n")
    (f,) = cc.brace_cc(go, "go")
    assert (f["start"], f["end"], f["cc"]) == (1, 7, 3)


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


def test_incomplete_fence_is_empty_generation():
    """Models occasionally emit only an opening fence; must not inject '```go' into source."""
    go = registry.languages.get("go")()
    from ceres.benchmarks.base import Task
    t = Task("t", "package p\n\nfunc f() bool {\n", "\n}\n", "", "", ["\nfunc"])
    assert go.extract_code("```go") == ""
    assert go.extract_code("```go\n") == ""
    assert go.assemble(t, "```go")["error"] == "empty_generation"
    assert go.assemble(t, "```go\n    return true\n}\n```")["error"] is None


def test_strip_echoed_go_func_header():
    go = registry.languages.get("go")()
    from ceres.benchmarks.base import Task
    prefix = "package p\n\nfunc separate_paren_groups(s string) []string {\n"
    t = Task("t", prefix, "\nfunc TestX(t *testing.T) {}\n", "", "", ["\nfunc"])
    raw = "```go\nfunc separate_paren_groups(s string) []string {\n    return nil\n}\n```"
    a = go.assemble(t, raw)
    assert a["error"] is None
    assert a["program"].count("func separate_paren_groups") == 1
    assert "return nil" in a["program"]


def test_echoed_doc_comment_and_header_is_stripped_before_stop_truncation():
    """Chat echo with its own doc comment: '\\nfunc' must not cut the answer down to the comment."""
    go = registry.languages.get("go")()
    from ceres.benchmarks.base import Task
    prefix = "package p_test\n\nimport (\n    \"testing\"\n)\n\n// Doc.\nfunc search(lst []int) int {\n"
    t = Task("t", prefix, "\nfunc TestSearch(t *testing.T) {}\n", "", "", ["\nfunc", "struct", "\n// "])
    raw = "```go\n// Doc.\n// more\nfunc search(lst []int) int {\n    return -1\n}\n\nfunc TestMine(t *testing.T) {}\n```"
    a = go.assemble(t, raw)
    assert a["program"] == prefix + "    return -1\n}\n" + t.suffix


def test_echoed_python_header_without_exact_prefix():
    py = registry.languages.get("python")()
    from ceres.benchmarks.base import Task
    t = Task("t", "from typing import List\n\n\ndef f(x: List[int]) -> int:\n    \"\"\"d\"\"\"\n", "\n\ncheck(f)\n", "", "",
             ["\ndef ", "\n#"])
    a = py.assemble(t, "```python\ndef f(x: List[int]) -> int:\n    return len(x)\n```")
    assert a["program"].count("def f") == 1 and "    return len(x)\n" in a["program"]
    # a body that opens with its own docstring is not mistaken for an echoed header
    b = py.assemble(t, '```python\n    """Count."""\n    return len(x)\n```')
    assert '    """Count."""\n' in b["program"]


def test_d_header_echoed_with_brace():
    d = registry.languages.get("d")()
    from ceres.benchmarks.base import Task
    t = Task("t", "/* doc */\nbool f(int x) \n", "\nunittest {}\nvoid main(){}\n", "", "", ["\n\n", "\nvoid"])
    a = d.assemble(t, "```d\nbool f(int x) {\n    int y = x;\n\n    return y > 0;\n}\n```")
    assert a["program"] == t.prefix + " {\n    int y = x;\n\n    return y > 0;\n}\n" + t.suffix


def test_whitespace_stops_only_apply_to_completions():
    rb = registry.languages.get("ruby")()
    from ceres.benchmarks.base import Task
    t = Task("t", "def f(x)\n", "\nrequire 'test/unit'\n", "", "", ["\nclass", "\ndef", "\n#", "\n\n"])
    body = "  y = x\n\n  y + 1\nend\n"
    assert rb.assemble(t, f"```ruby\n{body}```", "chat")["program"] == t.prefix + body + t.suffix
    assert rb.assemble(t, body, "completion")["program"] == t.prefix + "  y = x" + t.suffix


def test_completion_fence_closes_code():
    py = registry.languages.get("python")()
    assert py.extract("    return 1\n```\n\nThis works because ...", "completion") == "    return 1\n"
    assert py.extract("```python\n    return 1\n```\nprose", "completion") == "    return 1\n"
    assert py.extract("Sure:\n```python\n    return 1\n```", "chat") == "    return 1\n"


def test_java_plan():
    java = registry.languages.get("java")()
    p = java.plan("import java.util.*;\nclass Problem {\n    public static void main(String[] a) { assert(false); }\n}\n")
    assert p.filename == "Main.java" and "-ea" in p.run and p.run[-1] == "Problem"
    assert any("javatuples" in x for x in p.build) and any("javatuples" in x for x in p.run)
    q = java.plan("public class Solution {\n    public static void main(String[] a) {}\n}\n")
    assert q.filename == "Solution.java" and q.build[-1] == "Solution.java" and q.run[-1] == "Solution"


def test_harness_fail_on_stderr(tmp_path):
    import json
    import subprocess
    import sys
    from ceres.runner import container
    harness = container.HARNESS_ASSETS / "harness.py"
    work, scratch = tmp_path / "w", tmp_path / "s"
    work.mkdir(), scratch.mkdir()
    prog = "import sys; sys.stderr.write('FAILURE\\n')"

    def run(flag):
        spec = {"build": None, "run": [sys.executable, "-c", prog], "fail_on_stderr": flag, "tests": None,
                "repeats": 1, "timeout": 10, "output_limit": 1000}
        (work / "spec.json").write_text(json.dumps(spec))
        env = {"CERES_SCRATCH": str(scratch), "CERES_WORKDIR": str(work), "PATH": "/usr/bin:/bin"}
        out = subprocess.run([sys.executable, str(harness), str(work / "spec.json")], env=env, capture_output=True, text=True)
        return json.loads(out.stdout)["runs"][0]["passed"]

    assert run(False) is True and run(True) is False


def test_summarize_analysis_discards_scaffold_lint_and_null_is_not_zero():
    py = registry.languages.get("python")()
    prog = "def f(x):\n    return x\n"
    raw = {"functions": [{"name": "f", "start": 1, "end": 2, "cc": 3}], "lint": [{"line": 1, "rule": "E1"}, {"line": 2, "rule": "E2"}]}
    s = py.summarize_analysis(raw, prog, [2, 2])
    assert s["cognitive_complexity"] == 3 and s["linter_score"] == 1 and s["violations_per_100_loc"] == 100.0
    assert py.summarize_analysis({"functions": None, "lint": None}, prog, [2, 2])["cognitive_complexity"] is None
    # Analyzer ran but nothing covers the region → null, never a fake 0 (R8).
    assert py.summarize_analysis({"functions": [], "lint": []}, prog, [2, 2])["cognitive_complexity"] is None
    assert py.summarize_analysis({"functions": [{"name": "g", "start": 10, "end": 12, "cc": 9}], "lint": []},
                                 prog, [2, 2])["cognitive_complexity"] is None
    rk = registry.languages.get("racket")()
    assert rk.summarize_analysis({"forms": []}, "(define (f x) x)\n", [1, 1])["max_paren_nesting_depth"] is None


def test_swe_resolved_rate_is_per_instance():
    """With multiple samples, resolve rate is the fraction of instances with any success."""
    from ceres.benchmarks.swebench import SWEBench
    bench = SWEBench()
    # task a: sample0 fail, sample1 pass → resolved; task b: both fail → not
    flags = {"a": [False, True], "b": [False, False]}
    c = bench.correctness(flags, [1])
    assert c["resolved_rate"] == 0.5
    assert c["pct_resolved"] == 50.0
    # Must NOT average over samples (that would be 1/4 = 0.25).
    assert c["resolved_rate"] != 0.25
    assert bench.task_correctness([False, True], [1])["resolved"] is True


def test_file_fingerprint_changes_with_content(tmp_path):
    from ceres.util import file_fingerprint
    p = tmp_path / "h.py"
    p.write_text("a = 1\n")
    a = file_fingerprint([p])
    p.write_text("a = 2\n")
    assert file_fingerprint([p]) != a


def test_mbpp_target_does_not_match_name_substring():
    import ast
    from ceres.benchmarks._python_native import _mbpp_target
    src = "def a(x):\n    return x\ndef add(x, y):\n    return x + y\n"
    fns = [n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef)]
    t = _mbpp_target(fns, ["assert add(1, 2) == 3"])
    assert t is not None and t.name == "add"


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


def test_go_keeps_unused_model_imports():
    """Unused imports are the model's compile error; only imports used solely by dropped main/tests go."""
    from ceres.benchmarks.base import Task
    go = registry.languages.get("go")()
    prefix = 'package add_test\n\nimport (\n    "testing"\n)\n\nfunc add(a int, b int) int {\n'
    t = Task("t", prefix, "}\n\nfunc TestAdd(t *testing.T) {}\n", prefix, "", ["\nfunc"])
    raw = ('```go\nimport (\n    "fmt"\n    "sort"\n)\n\nfunc add(a int, b int) int {\n    return a + b\n}\n\n'
           'func main() {\n    fmt.Println(add(1, 2))\n}\n```')
    program = go.assemble(t, raw, "chat")["program"]
    assert '"sort"' in program and '"fmt"' not in program


def test_model_language_mode():
    raw = {"run_id": "x", "endpoints": [{"id": "e", "type": "openai_compatible", "model": "m"}],
           "benchmarks": ["humaneval", "swebench"], "languages": "model"}
    cfg = config.parse(raw)
    assert cfg.language_mode == "model"
    assert set(cfg.languages) == {"python", "go", "racket", "d"}
    pairs = config.validate_matrix(cfg)
    assert ("humaneval", "racket") in pairs and ("swebench", "go") in pairs
    assert ("swebench", "racket") not in pairs and not any(l in ("ruby", "rust", "java") for _, l in pairs)
    default = config.parse({k: v for k, v in raw.items() if k != "benchmarks"})
    assert {"humaneval", "mbpp"} <= set(default.benchmarks)
    assert not {"livecodebench", "swebench"} & set(default.benchmarks)
    assert config.parse({**raw, "benchmarks": ["livecodebench"]}).benchmarks == ["livecodebench"]
    with pytest.raises(config.ConfigError):
        config.parse({**raw, "languages": "all"})
    with pytest.raises(config.ConfigError):
        config.parse({**raw, "language_mode": "model", "languages": ["python"]})
