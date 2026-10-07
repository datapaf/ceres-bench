# CERES — Specification

**C**orrectness · **E**fficiency · **R**eadability · **E**(readability) · **S**tyle

CERES is a multi-aspect benchmark harness for code-generating LLMs. It evaluates
generated code along four metric groups — functional correctness, computational
efficiency, readability, and idiomatic style — across multiple benchmarks and
multiple programming languages, and reports every metric separately for all,
correct, and incorrect solutions.

This document is the authoritative specification. It is written to be
implementable from scratch; `/home/georgy/multi-aspect-bench` is a *reference
only* (see [§12](#12-relationship-to-multi-aspect-bench)).

---

## 1. Scope and goals

| Goal | Statement |
|---|---|
| G1 | Evaluate code quality beyond pass/fail, on four orthogonal aspects. |
| G2 | Never perform local LLM inference; always call a remote LLM endpoint. |
| G3 | Stay agnostic to LLM, benchmark, and programming language wherever possible. |
| G4 | Execute all untrusted generated code inside containers. |
| G5 | Emit a single structured JSON artifact keyed by LLM × benchmark × language. |

Non-goals: training or fine-tuning models, hosting models, serving a
leaderboard UI, and prompt optimization.

---

## 2. Terminology

- **Endpoint** — a remote, HTTP-reachable LLM inference service plus its
  credentials and model identifier.
- **Benchmark** — a dataset of tasks plus its native functional-correctness
  metric (for example MBPP with `pass@k`).
- **Task** — one problem instance from a benchmark.
- **Sample** — one generation produced by one endpoint for one task.
- **Solution** — a sample assembled into a runnable program (prompt scaffolding
  plus generated region).
- **Cohort** — a subset of solutions used for reporting: `all`, `correct`, or
  `incorrect`.
- **Metric group** — `correctness`, `efficiency`, `readability`, or `style`.

---

## 3. Requirements

Each requirement is normative and testable. `MUST` / `SHOULD` / `MAY` follow
RFC 2119.

### R1 — Remote inference only

CERES **MUST NOT** load model weights or run local inference. All generation
**MUST** happen over the network against a user-supplied endpoint.

- The user **MUST** be able to specify the endpoint *type*. At minimum an
  OpenAI-compatible provider **MUST** be supported (covering OpenAI, vLLM,
  TGI with OpenAI shim, Together, Fireworks, OpenRouter, Ollama's
  `/v1` surface, and similar).
- The provider layer **MUST** be pluggable so that non-OpenAI wire formats
  (Anthropic Messages, Google GenAI, raw text-completion servers) can be added
  without touching benchmark or metric code.
- Credentials **MUST** be supplied by the user via environment variable
  reference or a config file, and **MUST NOT** be written into result JSON,
  logs, or cached artifacts.
- Both chat-completion and text-completion request shapes **MUST** be
  supported, because `HumanEval`-style prompts are completion-shaped while
  `SWE-bench`-style prompts are instruction-shaped.
- The client **MUST** implement bounded retry with exponential backoff and
  jitter on `429` and `5xx`, a per-request timeout, and a configurable
  concurrency cap.
- Raw endpoint responses **MUST** be cached on disk keyed by
  `(endpoint_id, model, benchmark, language, task_id, sample_index,
  decoding_params_hash)` so that re-running evaluation does not re-bill
  generation.

### R2 — Modular, agnostic architecture

The implementation **MUST** separate the following concerns behind stable
interfaces, each independently extensible via a registry:

```
Provider   : prompt           -> raw completion text
Benchmark  : dataset          -> tasks, prompts, correctness metric
Language   : generation       -> runnable program, toolchain, analyzers
Metric     : solution + run   -> numeric value
Runner     : program          -> execution record (status, time, memory)
Reporter   : records          -> aggregated JSON
```

- Adding a new endpoint type, benchmark, language, or metric **MUST** require
  only a new module plus a registry entry — no edits to existing modules.
- No benchmark module **MAY** import a language module directly, and no metric
  **MAY** import a provider. Cross-cutting data **MUST** flow through plain
  serializable records.
- Language-specific logic (file extension, build command, run command, linter,
  complexity analyzer, prompt stop sequences) **MUST** be confined to the
  language plugin.
- Every plugin **MUST** declare its capabilities so that unsupported
  combinations are reported as `unsupported` rather than silently skipped or
  crashed.

### R3 — Supported benchmarks

CERES **MUST** support:

| Benchmark | Form | Native correctness metric |
|---|---|---|
| MBPP (multilingual) | function completion | `pass@k` |
| HumanEval (multilingual) | function completion | `pass@k` |
| SWE-bench (multilingual) | repository patch | resolved rate (`%resolved`) |
| LiveCodeBench | competitive programming, stdin/stdout | `pass@k` |

Multilingual MBPP and HumanEval **SHOULD** be sourced from the MultiPL-E
translations, which are the only widely used multilingual variants covering all
of [R4](#r4--supported-programming-languages).

### R4 — Supported programming languages

Metrics **MUST** be computable for: **Python, Java, Rust, Ruby, Racket, D.**

Per-language toolchains:

| Language | Run / build | Linter (style) | Readability analyzer |
|---|---|---|---|
| Python | CPython | `flake8` (or `ruff`) | `complexipy` (cognitive complexity) |
| Java | `javac` + JVM | `checkstyle` | SonarSource-style cognitive complexity calculator |
| Rust | `cargo` / `rustc` | `clippy` | cognitive complexity via `rust-code-analysis` |
| Ruby | MRI | `rubocop` | cognitive complexity via `rubocop` metrics / `flog` fallback |
| Racket | `racket` | `raco review` | maximum s-expression nesting depth |
| D | `dmd` / `ldc2` | `dscanner --styleCheck` | `cogito` (module cognitive complexity) |

Racket intentionally substitutes nesting depth for cognitive complexity: the
metric is defined over imperative control-flow structures that do not map onto
s-expressions. This substitution **MUST** be recorded in a separate JSON field
rather than reported as `cognitive_complexity`.

### R5 — Metric groups

Every run **MUST** produce the four groups: `correctness`, `efficiency`,
`readability`, `style`.

### R6 — Functional correctness

Correctness metrics **MUST** be the *native* metric of the benchmark, computed
by running the benchmark's own functional tests.

- `pass@k` for MBPP, HumanEval, and LiveCodeBench, computed with the unbiased
  estimator over `n >= k` samples.
- Resolved rate for SWE-bench, determined by applying the generated patch and
  running `FAIL_TO_PASS` / `PASS_TO_PASS` test sets.
- A solution's correctness verdict (`correct` / `incorrect`) **MUST** define its
  cohort membership for all other metric groups.

### R7 — Computational efficiency

Efficiency metrics quantify resource use of the *executed* solution:

- **Wall time** (`wall_time_ms`) — time proxy for time complexity.
- **Peak RSS** (`peak_rss_mb`) — space proxy for space complexity.

Requirements:

- Measurement **MUST** cover the solution process tree, not just the harness
  process, and **MUST** subtract harness baseline where the solution runs
  in-process.
- Each solution **MUST** be executed `repeat_count >= 3` times (default 5) and
  the **median** reported, to damp scheduler and JIT noise.
- Efficiency measurement runs **MUST** be serialized (concurrency 1) on a
  pinned CPU budget; parallel measurement invalidates timing.
- Per-repeat raw values **SHOULD** be retained for variance inspection.
- `cpu_user_ms` and `cpu_sys_ms` **MAY** additionally be reported.
- Solutions that time out, crash, or are non-deterministic across repeats
  **MUST** yield `null` efficiency values, not zeros.

### R8 — Readability

Readability is measured as **cognitive complexity** of the generated region
(lower is better), per the language analyzers in [R4](#r4--supported-programming-languages).

- Analysis **MUST** target the model-generated region, excluding harness tests
  and benchmark scaffolding, while still linting/parsing a syntactically valid
  whole file.
- Incomplete completions **SHOULD** be brace-balanced before analysis so that
  parsers do not fail on otherwise sound code.
- Unavailable analyzers **MUST** produce `null`, never `0`.

### R9 — Idiomatic style

Style is measured as **linter score**: the count of linter violations in the
generated region (lower is better), using each language's community-standard
linter and a pinned, version-locked configuration.

- Violations reported on prompt/scaffolding lines **MUST** be discarded.
- Linter and config versions **MUST** be recorded in the output so scores are
  comparable across runs.
- A normalized variant (`violations_per_100_loc`) **SHOULD** also be reported,
  since raw counts scale with solution length.

### R10 — Cohort reporting

Every metric in `efficiency`, `readability`, and `style` **MUST** be reported
for three cohorts:

- `all` — every solution produced.
- `correct` — solutions passing the benchmark's functional tests.
- `incorrect` — solutions failing them.

Each cohort entry **MUST** carry `mean`, `median`, `std`, and `n`. A cohort with
`n == 0` **MUST** serialize as `null` statistics with `n: 0`.

### R11 — Reference-only reuse

`/home/georgy/multi-aspect-bench` **MUST** be treated strictly as a reference
for metric definitions, analyzer invocation, and measurement methodology. CERES
**MUST NOT** be a fork, vendored copy, or in-place modification of it. The
codebase **MUST** start clean, with its own package layout, CLI, and
configuration schema.

### R12 — Containerized execution

All execution of generated code and all metric evaluation **MUST** happen inside
containers.

- The host process **MUST** only orchestrate; it **MUST NOT** execute generated
  code.
- One minimal image per language **MUST** be published, containing only that
  language's runtime, linter, and analyzer. A single universal image is
  explicitly rejected — bundling JVM, Rust, Racket, and D toolchains together
  would be neither lightweight nor reproducible.
- SWE-bench **MUST** use its own per-repository images, which are necessarily
  heavier; this is an accepted exception to the lightweight constraint.
- Containers **MUST** run with no network, a read-only root filesystem plus a
  writable scratch mount, a non-root user, dropped capabilities, and enforced
  CPU, memory, pid, wall-clock, and output-size limits.
- Image digests **MUST** be pinned and recorded in the output.

### R13 — User-selected inputs

The CLI **MUST** accept multiple endpoints, multiple benchmarks, and multiple
languages in one invocation, and evaluate the cross product of valid
combinations.

```
ceres run \
  --endpoint endpoints.yaml#qwen-vllm --endpoint endpoints.yaml#gpt-oss \
  --benchmark humaneval --benchmark mbpp \
  --language python --language rust --language racket \
  --samples 10 --repeats 5 \
  --out results/run-2026-10-07.json
```

- Invalid combinations (for example `--benchmark livecodebench --language d`)
  **MUST** be listed as `unsupported` with a reason, and **MUST NOT** abort the
  rest of the run.
- A dry-run mode **MUST** print the resolved execution matrix without issuing
  requests.
- Runs **MUST** be resumable from cached generations and partial results.

### R14 — Structured JSON output

A single JSON file **MUST** be produced, with metrics nested by LLM →
benchmark → language → metric group → metric → cohort → statistics.

See [§5](#5-output-schema) for the schema.

---

## 4. Architecture

```
                        ┌──────────────┐
                        │     CLI      │  endpoints × benchmarks × languages
                        └──────┬───────┘
                               │ resolved matrix
                        ┌──────▼───────┐
                        │ Orchestrator │  scheduling, caching, resume
                        └──┬────────┬──┘
             generation    │        │   evaluation
                ┌──────────▼─┐   ┌──▼─────────────┐
                │  Provider  │   │  Container     │
                │  registry  │   │  Runner        │
                └──────┬─────┘   └──┬─────────────┘
                       │            │
            ┌──────────▼──┐   ┌─────▼──────┐  ┌──────────────┐
            │  Benchmark  │   │  Language  │  │   Metric     │
            │  registry   │   │  registry  │  │   registry   │
            └─────────────┘   └────────────┘  └──────┬───────┘
                                                     │
                                              ┌──────▼───────┐
                                              │  Reporter    │ → JSON
                                              └──────────────┘
```

Pipeline stages, each independently resumable and separately cached:

1. **Resolve** — expand the input matrix, drop unsupported cells.
2. **Generate** — query endpoints concurrently; cache raw responses.
3. **Assemble** — extract code from responses, strip fences, repair
   indentation, build runnable programs per language.
4. **Execute** — run functional tests in containers; record verdicts.
5. **Measure** — re-run correct and incorrect solutions under the efficiency
   harness, serialized, with repeats.
6. **Analyze** — run readability and style analyzers in containers.
7. **Aggregate** — compute cohort statistics and native correctness metrics.
8. **Report** — emit the JSON artifact.

Stage 4 and stage 5 are deliberately separate: correctness runs may be
parallelized, efficiency runs may not.

---

## 5. Output schema

```json
{
  "schema_version": "1.0",
  "run": {
    "id": "run-2026-10-07T12-00-00Z",
    "started_at": "2026-10-07T12:00:00Z",
    "finished_at": "2026-10-07T13:42:11Z",
    "ceres_version": "0.1.0",
    "config": {
      "samples_per_task": 10,
      "repeats_per_solution": 5,
      "decoding": { "temperature": 0.2, "top_p": 0.95, "max_tokens": 1024 }
    },
    "unsupported_cells": [
      {
        "llm": "qwen-vllm",
        "benchmark": "livecodebench",
        "language": "d",
        "reason": "LiveCodeBench provides Python-only harnesses"
      }
    ]
  },
  "results": {
    "qwen-vllm": {
      "endpoint": {
        "type": "openai_compatible",
        "model": "Qwen3-Coder-Next",
        "base_url": "https://example.internal/v1"
      },
      "benchmarks": {
        "humaneval": {
          "languages": {
            "python": {
              "environment": {
                "image": "ghcr.io/datapaf/ceres-python@sha256:...",
                "toolchain": "CPython 3.12.4",
                "linter": "flake8 7.1.0",
                "readability_analyzer": "complexipy 2.0.0"
              },
              "counts": {
                "tasks": 164,
                "solutions": 1640,
                "correct": 1286,
                "incorrect": 354,
                "errored": 0
              },
              "metric_groups": {
                "correctness": {
                  "pass@1": 0.781,
                  "pass@10": 0.902
                },
                "efficiency": {
                  "wall_time_ms": {
                    "all":       { "mean": 41.2, "median": 38.0, "std": 12.4, "n": 1640 },
                    "correct":   { "mean": 39.8, "median": 37.0, "std": 10.1, "n": 1286 },
                    "incorrect": { "mean": 46.3, "median": 42.0, "std": 18.7, "n": 354 }
                  },
                  "peak_rss_mb": {
                    "all":       { "mean": 9.4, "median": 9.1, "std": 1.3, "n": 1640 },
                    "correct":   { "mean": 9.3, "median": 9.0, "std": 1.1, "n": 1286 },
                    "incorrect": { "mean": 9.8, "median": 9.4, "std": 1.9, "n": 354 }
                  }
                },
                "readability": {
                  "cognitive_complexity": {
                    "all":       { "mean": 6.1, "median": 5.0, "std": 3.8, "n": 1640 },
                    "correct":   { "mean": 5.7, "median": 5.0, "std": 3.2, "n": 1286 },
                    "incorrect": { "mean": 7.6, "median": 7.0, "std": 5.1, "n": 354 }
                  },
                  "max_paren_nesting_depth": null
                },
                "style": {
                  "linter_score": {
                    "all":       { "mean": 2.3, "median": 2.0, "std": 1.9, "n": 1640 },
                    "correct":   { "mean": 2.1, "median": 2.0, "std": 1.7, "n": 1286 },
                    "incorrect": { "mean": 3.0, "median": 3.0, "std": 2.4, "n": 354 }
                  },
                  "violations_per_100_loc": {
                    "all":       { "mean": 14.2, "median": 12.5, "std": 9.8, "n": 1640 },
                    "correct":   { "mean": 13.1, "median": 11.8, "std": 8.6, "n": 1286 },
                    "incorrect": { "mean": 18.0, "median": 16.1, "std": 12.9, "n": 354 }
                  }
                }
              }
            }
          }
        }
      }
    }
  }
}
```

Schema rules:

- Metric names are stable identifiers; units are encoded in the name
  (`_ms`, `_mb`).
- A metric not applicable to a language serializes as `null`, never `0` or
  omitted.
- `null` and `NaN` are distinct: `null` means *not measured / not applicable*;
  a numeric value always means *measured*.
- Per-task and per-solution records **SHOULD** be written to a sibling
  JSONL file (`<out>.details.jsonl`) rather than inflating the summary.

---

## 6. Correctness and cohort semantics

- A solution is `correct` iff the benchmark's functional tests pass within the
  configured limits. Timeouts and crashes count as `incorrect`.
- Solutions that fail to assemble (empty generation, unparseable output) are
  counted in `errored` and excluded from all cohorts, since they represent
  harness failure rather than model behavior.
- `pass@k` is computed over all samples, including errored ones, to avoid
  inflating correctness.

---

## 7. Determinism and reproducibility

- Decoding parameters, seeds where supported, dataset revisions, image digests,
  and tool versions **MUST** be recorded in the output.
- Dataset snapshots **MUST** be pinned by revision hash.
- Re-running with the same cache and config **MUST** reproduce identical
  correctness verdicts; efficiency values are expected to vary within the
  reported standard deviation.

---

## 8. Security

- Generated code is untrusted. It runs only in network-isolated, non-root,
  capability-dropped containers with hard resource caps.
- Credentials are read from the environment, never persisted, and redacted in
  all outputs.
- Benchmark datasets are verified by checksum before use.

---

## 9. Extensibility checklist

Adding a **language** requires: a language plugin (extension, build/run
commands, stop sequences), a minimal container image, a linter adapter, a
readability-analyzer adapter, and a capability declaration.

Adding a **benchmark** requires: a dataset loader, a prompt builder, a
correctness metric, and a declaration of which languages it covers.

Adding an **endpoint type** requires: a provider implementing the
prompt-to-text interface, plus credential handling.

Adding a **metric** requires: a metric module declaring its group, its unit,
its direction (lower/higher is better), and the languages it supports.

---

## 10. Known inconsistencies in the requirements

These were found while drafting and need decisions. Defaults are proposed so
implementation is not blocked.

### I1 — Benchmark × language coverage is not a full cross product

MBPP and HumanEval cover all six languages via MultiPL-E. The other two do not:

- **LiveCodeBench** is Python-only; its harness, scaffolding, and test
  format assume Python.
- **SWE-bench Multilingual** covers C, C++, Go, Java, JavaScript, PHP, Ruby,
  Rust, and TypeScript. Of CERES's six languages it provides **Java, Rust, and
  Ruby** only — there is no Racket or D coverage, and Python lives in the
  original SWE-bench rather than the multilingual split.

Realistic coverage:

| | Python | Java | Rust | Ruby | Racket | D |
|---|---|---|---|---|---|---|
| MBPP (MultiPL-E) | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| HumanEval (MultiPL-E) | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| SWE-bench | ✅ (orig.) | ✅ | ✅ | ✅ | ❌ | ❌ |
| LiveCodeBench | ✅ | ❌ | ❌ | ❌ | ❌ | ❌ |

**Proposed default:** treat the matrix as sparse. Declare coverage per
benchmark, report missing cells as `unsupported` with a reason, and never
fabricate a cell.

### I2 — Efficiency metrics are ill-defined for SWE-bench

`SWE-bench` asks for a repository patch, not a self-contained program. Peak RSS
and wall time would measure the repository's test suite, which is dominated by
project setup rather than by the model's contribution, and is therefore not
comparable across tasks or models.

**Proposed default:** for SWE-bench, report `correctness`, `readability`, and
`style` on the patched hunks, and set `efficiency` to `null` with
`reason: "not meaningful for repository-level patches"`. An opt-in flag could
enable test-suite timing as a diagnostic, clearly labeled as not comparable.

### I3 — Readability/style on patches versus whole functions

For MBPP, HumanEval, and LiveCodeBench the generated region is a contiguous
function body, so cognitive complexity and linter counts are well defined. For
SWE-bench the generated region is a diff spread across files.

**Proposed default:** for patch-shaped benchmarks, analyze the post-patch
versions of modified functions and report the delta against pre-patch, rather
than an absolute score.

### I4 — Cognitive complexity does not exist for Racket

The metric is defined over imperative control flow. No maintained Racket
implementation exists.

**Proposed default:** report `max_paren_nesting_depth` for Racket in a separate
field and leave `cognitive_complexity` as `null`, matching the reference
implementation's approach.

### I5 — "Lightweight containers" conflicts with the toolchain spread

A JVM plus Checkstyle, a Rust toolchain plus Clippy, Racket plus `raco review`,
and a D compiler plus D-Scanner and Cogito cannot coexist in a lightweight
image, and SWE-bench images are heavy by construction.

**Proposed default:** one minimal image per language (lightweight individually),
plus SWE-bench's own per-repository images as a documented exception.

### I6 — Linter scores are not comparable across languages

Violation counts depend on the linter and its ruleset. `flake8` defaults and
Checkstyle's `sun_checks.xml` have very different strictness, so a cross-language
average would be meaningless.

**Proposed default:** compare only within a language, pin rulesets by version,
and additionally report `violations_per_100_loc`. Do not define a cross-language
aggregate style score.

### I7 — Raw cognitive complexity and linter counts scale with length

Longer solutions accrue more of both, so the metrics partly measure verbosity.

**Proposed default:** report raw values plus length-normalized variants, and
always report solution LOC alongside.

### I8 — Correctness granularity differs from other groups

`pass@k` is a per-task aggregate, while efficiency, readability, and style are
per-solution distributions. They cannot be placed in the same cohort structure.

**Proposed default:** keep `correctness` as a flat map of metric name to scalar
(no cohorts — cohorts are *defined* by correctness), and use the
cohort/statistics structure only for the other three groups. This is reflected
in [§5](#5-output-schema).

### I9 — "Incorrect solutions" cohort can be empty or tiny

For strong models on HumanEval the incorrect cohort may contain only a handful
of solutions, making its mean and std unstable.

**Proposed default:** always emit `n`, and have consumers suppress statistics
below a configurable `min_cohort_n` (default 10) rather than dropping the
cohort.

---

## 11. Milestones

| Milestone | Deliverable |
|---|---|
| M1 | Core interfaces, registries, config schema, CLI skeleton, dry-run matrix. |
| M2 | OpenAI-compatible provider with caching, retry, and concurrency control. |
| M3 | Python language plugin end to end: HumanEval, all four metric groups. |
| M4 | Container runner with resource limits and the efficiency harness. |
| M5 | MBPP plus remaining five languages (Java, Rust, Ruby, Racket, D). |
| M6 | LiveCodeBench (Python). |
| M7 | SWE-bench Multilingual with the I2/I3 adaptations. |
| M8 | Reporter, JSON schema validation, and reproducibility metadata. |

---

## 12. Relationship to multi-aspect-bench

`/home/georgy/multi-aspect-bench` is consulted for:

- cognitive complexity invocation per language, including the Racket nesting-depth
  substitution;
- linter-score definition as post-prompt violation counts;
- the efficiency harness design — process-tree peak RSS, harness-baseline
  subtraction, median over repeats;
- the `correct` / `incorrect` / `all` cohort decomposition;
- brace-balancing of truncated completions before static analysis.

It is **not** the starting point. CERES is written fresh, without that
repository's `bigcode_eval` package structure, task classes, or CLI.
