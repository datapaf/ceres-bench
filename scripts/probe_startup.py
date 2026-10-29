#!/usr/bin/env python3
"""Probe: how much of a trivial solution's measured cost survives the start-up subtraction."""
from __future__ import annotations

import json
import sys

from ceres.config import ExecCfg
from ceres.languages.go import Go
from ceres.languages.racket import Racket
from ceres.pipeline import net_of_startup, summarize_measurement
from ceres.runner.container import ContainerRunner

REPEATS = 5
runner = ContainerRunner(ExecCfg(timeout_s=45, memory_mb=2048, measure_cpuset="0"))


def measure(lang, program):
    res = runner.execute(lang, program, None, repeats=REPEATS, cpuset="0")
    m = summarize_measurement(res, REPEATS)
    if m["reason"]:
        print("  !", m["reason"], (res.get("build") or {}).get("stderr", "")[-300:], file=sys.stderr)
    return m


def racket_prog(n_checks: int, body: str = "(+ x 1)") -> str:
    checks = "".join(f"    (check-equal? (candidate {i}) {eval_inc(i, body)})\n" for i in range(n_checks))
    return ("#lang racket\n\n"
            f"(define (f x)\n  {body})\n\n"
            "(require rackunit)\n\n"
            "(define (test-humaneval)\n  (let (( candidate f))\n" + checks + "))\n\n(test-humaneval)\n")


def eval_inc(i, body):
    return i + 1


def go_prog(n_checks: int) -> str:
    checks = "".join(f"        {{actual: f({i}), expected: {i + 1}}},\n" for i in range(n_checks))
    return ("package f_test\n\nimport (\n    \"testing\"\n    \"fmt\"\n)\n\n"
            "func f(x int) int {\n    return x + 1\n}\n\n"
            "func TestF(t *testing.T) {\n    candidate := f\n    type test struct {\n        actual   interface{}\n        expected interface{}\n    }\n"
            "    tests := []test{\n" + checks.replace("f(", "candidate(") + "    }\n\n"
            "    for i, tc := range tests {\n        t.Run(fmt.Sprintf(\"test num % d\", i), func(t *testing.T) {\n"
            "            if tc.actual != tc.expected { t.Errorf(\"fail\") }\n        })\n    }\n}\n")


def row(name, m, base):
    net = net_of_startup(m, base, 1)
    print(f"{name:34} cpu_total {m['cpu_total_ms']!s:>8}  startup {base['cpu_total_ms']!s:>8}  "
          f"-> cpu_time_ms {net['cpu_time_ms']!s:>8} | peak {m['peak_rss_mb']!s:>8} startup {base['peak_rss_mb']!s:>8} "
          f"-> extra_rss {net['extra_rss_mb']}")
    return net


def main():
    out = {}
    rk = Racket()
    for n in (1, 8, 40):
        p = racket_prog(n)
        base = measure(rk, rk.startup_program(p))
        out[f"racket_{n}"] = row(f"racket trivial, {n} checks", measure(rk, p), base)
    p = "#lang racket\n(require rackunit)\n"
    out["racket_empty"] = row("racket startup vs itself", measure(rk, p), measure(rk, rk.startup_program(p)))

    go = Go()
    for n in (1, 8, 40):
        p = go_prog(n)
        base = measure(go, go.startup_program(p))
        out[f"go_{n}"] = row(f"go trivial, {n} cases", measure(go, p), base)
    json.dump(out, open("/tmp/probe_startup.json", "w"), indent=1, default=str)


if __name__ == "__main__":
    main()
