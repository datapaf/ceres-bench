"""Manual end-to-end check against the real language containers (needs Docker + cached datasets).

For HumanEval_0 in every language, a correct and a wrong chat-style answer (echoing the header
with a doc comment, as models do) go through assemble -> execute -> measure -> analyze.
"""
import sys
import tempfile
from pathlib import Path

from ceres import registry
from ceres.config import ExecCfg
from ceres.pipeline import Evaluator
from ceres.runner.container import ContainerRunner
from ceres.util import Cache

BODIES = {
    "python": ("    for i in range(len(numbers)):\n        for j in range(i + 1, len(numbers)):\n"
               "            if abs(numbers[i] - numbers[j]) < threshold:\n                return True\n    return False\n",
               "    return False\n"),
    "java": ("        for (int i = 0; i < numbers.size(); i++) {\n            for (int j = i + 1; j < numbers.size(); j++) {\n"
             "                if (Math.abs(numbers.get(i) - numbers.get(j)) < threshold) {\n                    return true;\n"
             "                }\n            }\n        }\n        return false;\n    }\n",
             "        return false;\n    }\n"),
    "go": ("    for i := 0; i < len(numbers); i++ {\n        for j := i + 1; j < len(numbers); j++ {\n"
           "            d := numbers[i] - numbers[j]\n            if d < 0 {\n                d = -d\n            }\n\n"
           "            if d < threshold {\n                return true\n            }\n        }\n    }\n    return false\n}\n",
           "    return false\n}\n"),
    "rust": ("    for i in 0..numbers.len() {\n        for j in i + 1..numbers.len() {\n"
             "            if (numbers[i] - numbers[j]).abs() < threshold {\n                return true;\n            }\n"
             "        }\n    }\n    false\n}\n",
             "    false\n}\n"),
    "ruby": ("  numbers.each_with_index do |a, i|\n    numbers.each_with_index do |b, j|\n\n"
             "      return true if i != j && (a - b).abs < threshold\n    end\n  end\n  false\nend\n",
             "  false\nend\n"),
    "racket": ("  (for*/or ([i (in-range (length numbers))]\n             [j (in-range (add1 i) (length numbers))])\n"
               "    (< (abs (- (list-ref numbers i) (list-ref numbers j))) threshold)))\n",
               "  #f)\n"),
    "d": ("{\n    import std.math : abs;\n    foreach (i; 0 .. numbers.length)\n        foreach (j; i + 1 .. numbers.length)\n"
          "        {\n\n            if (abs(numbers[i] - numbers[j]) < threshold)\n                return true;\n        }\n"
          "    return false;\n}\n",
          "{\n    return false;\n}\n"),
}


def main(langs):
    runner = ContainerRunner(ExecCfg(timeout_s=30, memory_mb=1024))
    ok = True
    with tempfile.TemporaryDirectory() as td:
        ev = Evaluator(runner, Cache(Path(td)), repeats=3, parallelism=4, measure_cpuset=None)
        for l in langs:
            lang = registry.languages.get(l)()
            tasks, _ = registry.benchmarks.get("humaneval")().load(l, None, 1)
            t = tasks[0]
            header = [x for x in t.prefix.splitlines() if x.strip()]
            header = next(x for x in reversed(header) if lang.header_re is None or __import__("re").match(lang.header_re, x))
            items = []
            for i, body in enumerate(BODIES[l]):
                raw = f"Here you go:\n```{l}\n// echoed doc\n{header.strip()}\n{body}```\nDone."
                if l in ("python", "ruby"):
                    raw = raw.replace("// echoed doc", "# echoed doc")
                elif l == "racket":
                    raw = raw.replace("// echoed doc", ";; echoed doc")
                items.append({"task_id": t.task_id, "sample_index": i, **lang.assemble(t, raw, "chat")})
            recs = ev.process(lang, items, {t.task_id: t})
            for r, expect in zip(recs, (True, False)):
                m, a, e = r["measure"] or {}, r["analysis"] or {}, r["exec"] or {}
                good = r["correct"] is expect and r["status"] == "ok"
                if expect:
                    good &= m.get("cpu_time_ms") is not None and m.get("extra_rss_mb") is not None and a.get("error") is None
                    good &= (a.get("cognitive_complexity") or a.get("max_paren_nesting_depth")) is not None
                ok &= good
                print(f"{'OK ' if good else 'BAD'} {l:7} expect={expect!s:5} correct={r['correct']!s:5} status={r['status']}"
                      f" cpu={m.get('cpu_time_ms')} (startup {(m.get('startup') or {}).get('cpu_total_ms')})"
                      f" xrss={m.get('extra_rss_mb')} reason={m.get('reason')}"
                      f" cc={a.get('cognitive_complexity')} depth={a.get('max_paren_nesting_depth')}"
                      f" lint={a.get('linter_score')} aerr={a.get('error')}")
                if not good:
                    print("   build:", (e.get("build") or {}).get("stderr", "")[-600:])
                    print("   run:", ((e.get("runs") or [{}])[0]).get("stderr", "")[-600:])
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:] or list(BODIES)))
