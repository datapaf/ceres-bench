# CERES (**C**orrectness, **E**fficiency, **Re**eadability, **S**tyle) Specification

CERES is a multi-aspect benchmark harness for code-generating LLMs. It evaluates generated code along four metric groups (functional correctness, computational efficiency, readability, and idiomatic style)  across multiple benchmarks and multiple programming languages, and reports every metric separately for all, correct, and incorrect solutions.

This document is the authoritative specification. It is written to be
implementable from scratch; `/home/georgy/multi-aspect-bench` is a *reference
only* for metric definitions and reporting layout (for example `metrics.xlsx`).

---



## 1. Scope and goals


| Goal | Statement                                                                                                    |
| ---- | ------------------------------------------------------------------------------------------------------------ |
| G1   | Evaluate code quality beyond pass/fail, on four orthogonal aspects.                                          |
| G2   | Never perform local LLM inference; always call a remote LLM endpoint with postprocessing to measure metrics. |
| G3   | Stay agnostic to LLM, benchmark, and programming language wherever possible.                                 |
| G4   | Execute all generated code inside containers.                                                                |
| G5   | Emit structured JSON (summary + per-task), composite `ceres_score`, and an append-only `.xlsx` under `results/`. |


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
- **Normalization mode** — how lower-is-better raw metrics are turned into
  comparable sub-scores: `none`, `absolute`, or `baseline_model`
  (see [§6](#6-ceres-score-ceres_score)).
- **`ceres_score`** — composite scalar per LLM × benchmark × language cell,
  combining native correctness with efficiency, readability, and style.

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
`(endpoint_id, model, benchmark, language, task_id, sample_index, decoding_params_hash)` so that re-running evaluation does not re-bill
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
Reporter   : records          -> JSON (summary + per-task), .xlsx append
```

- Adding a new endpoint type, benchmark, language, or metric **MUST** require
only a new module plus a registry entry — no edits to existing modules.
- No benchmark module **MAY** import a language module directly, and no metric
**MAY** import a provider. Cross-cutting data **MUST** flow through plain
serializable records.
- Language-specific logic (file extension, build command, run command, linter,
complexity analyzer, prompt stop sequences) **MUST** be confined to the
language plugin.
- Every plugin **MUST** declare its capabilities. Requested benchmark ×
  language pairs outside that declaration **MUST** be rejected before any
  generation or evaluation runs (see [R13](#r13--user-selected-inputs)).



### R3 — Supported benchmarks

CERES **MUST** support:


| Benchmark                | Form                                  | Native correctness metric   |
| ------------------------ | ------------------------------------- | --------------------------- |
| MBPP (multilingual)      | function completion                   | `pass@k`                    |
| HumanEval (multilingual) | function completion                   | `pass@k`                    |
| SWE-bench (multilingual) | repository patch                      | resolved rate (`%resolved`) |
| LiveCodeBench            | competitive programming (stdin/stdout and functional) | `pass@k`                    |


Multilingual MBPP and HumanEval **SHOULD** be sourced from the MultiPL-E
translations, which are the only widely used multilingual variants covering all
of [R4](#r4--supported-programming-languages).

LiveCodeBench **MUST** be adapted so that every language in [R4](#r4--supported-programming-languages)
can be evaluated: stdin/stdout problems use a language-agnostic I/O harness,
and functional-format problems use per-language signatures, type mappings, and
invocation scaffolding (MultiPL-E-style translations, maintained alongside
dataset refreshes).

### R4 — Supported programming languages

Metrics **MUST** be computable for: **Python, Java, Go, Rust, Ruby, Racket, D.**

Per-language toolchains:


| Language | Run / build       | Linter (style)          | Readability analyzer                                         |
| -------- | ----------------- | ----------------------- | ------------------------------------------------------------ |
| Python   | CPython           | `flake8` (or `ruff`)    | `complexipy` (cognitive complexity)                          |
| Java     | `javac` + JVM     | `checkstyle`            | SonarSource-style cognitive complexity calculator            |
| Go       | `go`              | `revive` + `gofmt`      | SonarSource-style cognitive complexity calculator            |
| Rust     | `cargo` / `rustc` | `clippy`                | cognitive complexity via `rust-code-analysis`                |
| Ruby     | MRI               | `rubocop`               | cognitive complexity via `rubocop` metrics / `flog` fallback |
| Racket   | `racket`          | `raco review`           | maximum s-expression nesting depth                           |
| D        | `dmd` / `ldc2`    | `dscanner --styleCheck` | `cogito` (module cognitive complexity)                       |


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

- **CPU time** (`cpu_time_ms`, scored) — median user+sys CPU of the solution
  minus the CPU of an *empty program* that loads the same runtime and test
  framework (once per stdin case), floored at 0. Time-complexity proxy that
  is not dominated by interpreter/JVM/Racket start-up.
- **Extra RSS** (`extra_rss_mb`, scored) — median peak RSS minus that of the
  same empty program, floored at 0. Space-complexity proxy.
- **Wall time** (`wall_time_ms`) and **Peak RSS** (`peak_rss_mb`) — raw values
  including start-up; reported, not scored. The empty program's measurements are
  stored under `measure.startup`.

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
codebase **MUST** start clean, with its own package layout, thin CLI, and
YAML configuration schema ([R13](#r13--yaml-run-configuration)).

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



### R13 — YAML run configuration

All run arguments and settings **MUST** be supplied through a single YAML
configuration file. The CLI **MUST** expose only a thin entrypoint (for example
`ceres run --config <path>` and `ceres run --config <path> --dry-run`); it
**MUST NOT** require equivalent settings as long-form CLI flags.

The config **MUST** support at least:

- `run_id` — identifier for artifacts under `results/`.
- `endpoints` — one or more endpoint definitions (type, base URL, model id,
  credential env-var references, concurrency, timeouts).
- `benchmarks` — list of benchmark ids.
- `languages` — list of programming language ids.
- `samples_per_task`, `repeats_per_solution`, and decoding parameters.
- `normalization` — one of `none`, `absolute`, `baseline_model`
  (see [R17](#r17--composite-ceres_score) and [§6](#6-ceres-score-ceres_score)).
- `ceres_score` — group weights and guardrails (`min_cohort_n`, sub-score cap).
- Optional `baseline` — required when `normalization: baseline_model` (see
  [§6.4](#64-normalization-modes)).

Example:

```yaml
run_id: run-2026-10-07

endpoints:
  - id: qwen-vllm
    type: openai_compatible
    base_url: https://example.internal/v1
    model: Qwen3-Coder-Next
    api_key_env: CERES_QWEN_API_KEY
  - id: gpt-oss
    type: openai_compatible
    base_url: https://example.internal/v1
    model: openai/gpt-oss-120b
    api_key_env: CERES_GPT_API_KEY

benchmarks: [humaneval, mbpp]
languages: [python, rust, racket]

samples_per_task: 10
repeats_per_solution: 5
decoding:
  temperature: 0.2
  top_p: 0.95
  max_tokens: 1024

normalization: baseline_model
baseline: {run_id: run-2026-09-30, endpoint_id: qwen-vllm}

ceres_score:
  weights:
    efficiency: 1
    readability: 1
    style: 1
  min_cohort_n: 10
  sub_score_cap: 1.25

baseline:
  run_id: baseline-2026-09-01
  endpoint_id: qwen-vllm
```

- Before generation, CERES **MUST** validate the config schema, every
  requested `(benchmark, language)` pair against benchmark capability
  declarations, and normalization prerequisites (for example `baseline_model`
  without `baseline` **MUST** fail).
- Any incompatible `(benchmark, language)` pair **MUST** cause the run to
  **fail immediately** with a clear error listing each invalid pair and the
  reason (for example `swebench` + `racket`: no multilingual SWE-bench tasks
  for Racket).
- Dry-run **MUST** print the resolved execution matrix without issuing
  requests and **MUST** use the same validation rules (exit non-zero on
  failure).
- Runs **MUST** be resumable from cached generations and partial results.
- The effective config (secrets redacted) **MUST** be copied into run output
  metadata.



### R14 — Structured JSON output

CERES **MUST** produce two JSON files per run under [R16](#r16--results-artifacts):

1. **Summary JSON** (`<run_id>.summary.json`) — aggregate metrics nested by
   LLM → benchmark → language → metric group → metric → cohort → statistics.
2. **Per-task JSON** (`<run_id>.per_task.json`) — the same metric groups and
   cohort structure as the summary, but keyed by `task_id` within each
   LLM × benchmark × language cell (including per-task correctness such as
   `pass@k` inputs and per-task cohort statistics where applicable).

See [§5](#5-output-schema) for the summary schema; per-task records **MUST**
use the same field names and units so summary values are reproducible as
aggregates over tasks.

### R15 — Excel workbook

After metrics are computed, CERES **MUST** automatically append the run's
results to a workbook at `results/metrics.xlsx` (creating the file on first
use). Layout **MUST** follow `/home/georgy/multi-aspect-bench/metrics.xlsx` as
reference:

- **Sampling Params** — decoding and sampling configuration per model/run.
- **Correctness** — native correctness metrics (for example `pass@1`, `pass@5`)
  by model and language.
- **Wall Time (Correct), ms** — efficiency wall-time statistics for the
  `correct` cohort.
- **RSS (Correct), mb** — peak RSS for the `correct` cohort.
- **CC / Depth (Correct)** — readability (cognitive complexity and Racket
  nesting depth columns as applicable).
- **Linter Score (Correct)** — style metrics for the `correct` cohort.
- **CERES Score** (or equivalent) — `ceres_score` and decomposition
  (`C`, `S_E`, `S_R`, `S_S`, `Q`) per model and language when normalization
  is enabled.

Each sheet **MUST** add a new row (or clearly delimited block) per completed
run without overwriting prior runs. Column semantics (Mean / Median / Std,
language columns) **MUST** stay consistent with the reference workbook.

### R16 — Results artifacts

All run outputs **MUST** be written under the repository's `results/`
directory (created if missing). A single run **MUST** include at least:

- `<run_id>.summary.json`
- `<run_id>.per_task.json`
- updates to `results/metrics.xlsx` per [R15](#r15--excel-workbook)

Cached generations, execution traces, and optional detail logs **SHOULD** live
under `results/<run_id>/` so the top level stays a stable index of summaries.
Secrets and raw credentials **MUST NOT** appear in any file under `results/`.

### R17 — Composite `ceres_score`

When `normalization` is not `none`, CERES **MUST** compute `ceres_score` per
LLM × benchmark × language cell as defined in [§6](#6-ceres-score-ceres_score).

- The decomposition `(C, S_E, S_R, S_S, Q, ceres_score)` **MUST** appear in
  summary JSON, per-task JSON (where defined), and a dedicated row/block in
  `results/metrics.xlsx`.
- When `normalization: none`, raw metric groups **MUST** still be reported;
  `ceres_score` and quality sub-scores **MUST** be `null` with
  `reason: "normalization_disabled"`.
- When the `correct` cohort is below `ceres_score.min_cohort_n`, `ceres_score`
  **MUST** be `null` while component raw metrics and `C` **MUST** still be
  reported.

---



## 4. Architecture

```
                        ┌──────────────┐
                        │     CLI      │  --config run.yaml
                        └──────┬───────┘
                               │ validated config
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
                                              │  Reporter    │ → results/
                                              └──────────────┘
```

Pipeline stages, each independently resumable and separately cached:

1. **Resolve** — expand the input matrix; fail fast on incompatible
   benchmark × language pairs.
2. **Generate** — query endpoints concurrently; cache raw responses.
3. **Assemble** — extract code from responses, strip fences, repair
  indentation, build runnable programs per language.
4. **Execute** — run functional tests in containers; record verdicts.
5. **Measure** — re-run correct and incorrect solutions under the efficiency
  harness, serialized, with repeats.
6. **Analyze** — run readability and style analyzers in containers.
7. **Aggregate** — compute cohort statistics, native correctness metrics, and
   `ceres_score` (per normalization mode).
8. **Report** — write summary and per-task JSON under `results/`, append
   `results/metrics.xlsx`.

Stage 4 and stage 5 are deliberately separate: correctness runs may be
parallelized, efficiency runs may not.

---



## 5. Output schema

### 5.1 Summary JSON (`<run_id>.summary.json`)

```json
{
  "schema_version": "1.0",
  "artifact": "summary",
  "run": {
    "id": "run-2026-10-07T12-00-00Z",
    "started_at": "2026-10-07T12:00:00Z",
    "finished_at": "2026-10-07T13:42:11Z",
    "ceres_version": "0.1.0",
    "config": {
      "samples_per_task": 10,
      "repeats_per_solution": 5,
      "decoding": { "temperature": 0.2, "top_p": 0.95, "max_tokens": 1024 },
      "normalization": "baseline_model",
      "ceres_score": {
        "weights": { "efficiency": 1, "readability": 1, "style": 1 },
        "min_cohort_n": 10,
        "sub_score_cap": 1.25
      }
    }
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
              },
              "ceres_score": {
                "normalization": "baseline_model",
                "C": 0.781,
                "S_E": 1.002,
                "S_R": 0.909,
                "S_S": 0.714,
                "Q": 0.867,
                "ceres_score": 0.677,
                "cohort": "correct",
                "n_correct": 1286
              }
            }
          }
        }
      }
    }
  }
}
```

### 5.2 Per-task JSON (`<run_id>.per_task.json`)

The per-task file **MUST** share the same `run` metadata block as the summary.
Under `results`, each LLM → benchmark → language node **MUST** contain a
`tasks` object keyed by `task_id`. Each task entry **MUST** include:

- `correctness` — task-level native metrics (for example whether any sample
  passed, sample-level pass flags used for `pass@k`, and computed task
  `pass@k` contributions where applicable).
- `metric_groups` — the same four groups as the summary, with cohort
  statistics computed **only over solutions for that task** (not global
  aggregates).
- `ceres_score` — optional per-task composite per [§6](#6-ceres-score-ceres_score)
  when normalization is enabled.

Optional per-solution arrays **MAY** be nested under a task for debugging,
but the required contract is task-level metrics mirroring the summary schema.

### 5.3 Schema rules

- Metric names are stable identifiers; units are encoded in the name
  (`_ms`, `_mb`).
- A metric not applicable to a language serializes as `null`, never `0` or
  omitted.
- `null` and `NaN` are distinct: `null` means *not measured / not applicable*;
  a numeric value always means *measured*.
- Summary values **MUST** be derivable from per-task records except for
  benchmark-level correctness estimators that are defined only at dataset scope
  (for example global `pass@k`), which **MUST** still appear in both files
  with consistent definitions.

---



## 6. CERES score (`ceres_score`)

`ceres_score` is the headline composite for a single LLM × benchmark ×
language cell. It rewards models that pass functional tests **and** produce
correct solutions whose efficiency, readability, and style are close to (or better
than) a chosen baseline model, without letting style compensate for failing tests.

### 6.1 Formula

Let \(C\) be the cell's native correctness scalar (`pass@1` for `pass@k`
benchmarks, or resolved rate for SWE-bench).

Let \(S_E, S_R, S_S \in [0, \text{cap}]\) be efficiency, readability, and
style group scores (see [§6.2](#62-per-metric-sub-scores)). Default
\(\text{cap} = 1.25\) from config (`ceres_score.sub_score_cap`).

With non-negative weights \(w_E, w_R, w_S\) (default equal):

\[
Q = \left(S_E^{w_E} \cdot S_R^{w_R} \cdot S_S^{w_S}\right)^{1/(w_E+w_R+w_S)}
\]

\[
\text{ceres\_score} = C \times Q
\]

Interpretation: **1.0** means perfect correctness with baseline-parity quality
on all three non-correctness groups; values above 1.0 are allowed when sub-scores
exceed the baseline (capped). Correctness is multiplicative so quality metrics
cannot offset functional failure.

### 6.2 Per-metric sub-scores

Sub-scores apply only when `normalization` is not `none`. Each applies to a
**lower-is-better** raw metric and compares the model with the baseline **on the
same task**. Gold/reference solutions **MUST NOT** be used (neither in prompts nor
as normalizers).

For task \(t\) solved by both sides, with \(v_t\), \(b_t\) the model's and the
baseline's `correct`-cohort medians and smoothing constant \(k_m\):

\[
r_t = \frac{v_t + k_m}{b_t + k_m}
\]

The cell ratio is the geometric mean over the \(n\) paired tasks, and the
sub-score maps it to \([0, \text{cap}]\):

\[
r = \Big(\prod_{t} r_t\Big)^{1/n}, \qquad
s = \text{clip}\!\left(\frac{2}{1+r},\ 0,\ \text{cap}\right)
\]

Pairing per task is mandatory: a ratio of pooled medians would reward a model
that solves only easy (short, cheap) tasks. The geometric mean makes "2× worse
on one task, 2× better on another" parity. \(r = 1\) yields \(s = 1\).

Smoothing keeps 0 values (clean lint, branch-free code, no extra memory) defined
and treats differences far below \(k_m\) as noise:

| Metric | \(k_m\) |
| ------ | ------- |
| `cpu_time_ms` | 10 |
| `extra_rss_mb` | 2 |
| `cognitive_complexity`, `max_paren_nesting_depth`, `violations_per_100_loc` | 1 |

| Group | Raw metrics combined | Group score |
| ----- | -------------------- | ----------- |
| \(S_E\) | `cpu_time_ms`, `extra_rss_mb` | arithmetic mean of sub-scores |
| \(S_R\) | `cognitive_complexity` **or** `max_paren_nesting_depth` (Racket) | single sub-score |
| \(S_S\) | `violations_per_100_loc` | single sub-score |

Efficiency, readability, and style for `ceres_score` **MUST** use only the
`correct` cohort. The `all` and `incorrect` cohorts remain in output for
analysis but **MUST NOT** enter \(Q\).

If any required sub-score is missing (`null`, e.g. no task solved by both
sides), \(Q\) and `ceres_score` **MUST** be `null` with a reason listing missing
inputs. The block records `ratios` and `n_tasks_paired` per metric.

### 6.3 Roll-up across tasks, languages, and benchmarks

- **Per-task** `ceres_score` uses task-local \(C\) and \(r_t\); it is `null`
  when either side has no correct solution for the task.
- **Cell** `ceres_score` uses dataset-level \(C\) and the per-task geometric
  mean \(r\) above.
- **Macro-averages** across languages or benchmarks (for leaderboards) **MUST**
  use equal weight per cell, not weighted by task count.

### 6.4 Normalization modes

The user **MUST** select `normalization` in the run YAML:

| Mode | Behavior | `ceres_score` |
| ---- | -------- | ------------- |
| `none` | Report raw cohort statistics only; no sub-scores. | `null` (`normalization_disabled`) |
| `absolute` | No baseline or reference; see [§6.7](#67-absolute-mode). `ceres_score` is a penalty: lower is better, 0 is ideal, unbounded above. | computed |
| `baseline_model` | \(b_t\) are the per-task correct-cohort medians from a prior run identified by `baseline.run_id` and `baseline.endpoint_id` for the same benchmark × language. | computed |

When `normalization: baseline_model`, the config **MUST** include `baseline`
with `run_id` and `endpoint_id`. CERES **MUST** load baseline artifacts from
`results/` or fail with a clear error. The baseline run must use the same
metric definitions (re-run it after metric changes).

### 6.5 Worked example

Python / HumanEval, `pass@1 = 0.781`, `normalization: baseline_model`, cell
ratios (geometric means of per-task ratios):

| Metric | \(r\) | \(s = 2/(1+r)\) |
| ------ | ----- | ----- |
| `cpu_time_ms` | 1.10 | 0.952 |
| `extra_rss_mb` | 0.90 | 1.053 |
| `cognitive_complexity` | 1.20 | 0.909 |
| `violations_per_100_loc` | 1.80 | 0.714 |

\(S_E = 1.002\), \(S_R = 0.909\), \(S_S = 0.714\) → \(Q = 0.867\) →
**`ceres_score` = 0.677**.

### 6.6 Reporting requirements

Every `ceres_score` block **MUST** include:
`normalization`, `C`, `S_E`, `S_R`, `S_S`, `Q`, `ceres_score`, `cohort`
(always `correct` for the composite), and `n_correct`. When normalization uses
a baseline, **MUST** include `normalizer_revision` (baseline `run_id`/`endpoint_id`).

### 6.7 Absolute mode

Used when no baseline run exists. Every **correct** solution \(i\) gets a quality
factor from fixed scale constants \(\tau_m\) (the metric value that halves the
factor; config `ceres_score.scales`, recorded on the cell):

\[
f_m = \frac{1}{1 + v_m/\tau_m}, \quad
E_i = \sqrt{f_{\text{cpu}}\, f_{\text{rss}}},\ R_i = f_{\text{CC or depth}},\ S_i = f_{\text{viol}}, \quad
q_i = \left(E_i^{w_E} R_i^{w_R} S_i^{w_S}\right)^{1/\sum w}
\]

Defaults: `cpu_time_ms` 100, `extra_rss_mb` 32, `cognitive_complexity` 15,
`max_paren_nesting_depth` 8, `violations_per_100_loc` 10. A group with no
measurement is left out of \(q_i\) and counted in `n_partial`.

With \(T\) tasks and \(n\) samples each:

\[
P = \frac{1}{T}\sum_t \frac{1}{n}\sum_i \mathbb{1}[i\ \text{correct}]\, q_i, \qquad
\text{ceres\_score} = -\ln P = \underbrace{-\ln \text{pass@1}}_{\texttt{penalty\_correctness}}
\ \underbrace{-\ \ln \tfrac{P}{\text{pass@1}}}_{\texttt{penalty\_quality}}
\]

Lower is better (`lower_is_better: true`), 0 is ideal, unbounded above. Solving
a task always lowers the score however poor the code, so solving harder tasks is
never penalised. `Q` \(= P/\text{pass@1}\) is the mean quality of correct
solutions; `S_E`, `S_R`, `S_S` are group means over correct solutions. `null`
with `no_correct_solution` when \(P = 0\). Efficiency on an absolute scale is
coarse: it only separates solutions on tasks whose net CPU time approaches \(\tau\).

---



## 7. Correctness and cohort semantics

- A solution is `correct` iff the benchmark's functional tests pass within the
configured limits. Timeouts and crashes count as `incorrect`.
- Solutions that fail to assemble (empty generation, unparseable output) are
counted in `errored` and excluded from all cohorts, since they represent
harness failure rather than model behavior.
- `pass@k` is computed over all samples, including errored ones, to avoid
inflating correctness.

---



## 8. Determinism and reproducibility

- Decoding parameters, seeds where supported, dataset revisions, image digests,
and tool versions **MUST** be recorded in the output.
- Dataset snapshots **MUST** be pinned by revision hash.
- Re-running with the same cache and config **MUST** reproduce identical
correctness verdicts; efficiency values are expected to vary within the
reported standard deviation.

---



## 9. Security

- Generated code is untrusted. It runs only in network-isolated, non-root,
capability-dropped containers with hard resource caps.
- Credentials are read from the environment, never persisted, and redacted in
all outputs.
- Benchmark datasets are verified by checksum before use.

---



## 10. Extensibility checklist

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



## 11. Known inconsistencies in the requirements

These were found while drafting and need decisions. Defaults are proposed so
implementation is not blocked.

### I1 — Benchmark × language coverage is not a full cross product

MBPP, HumanEval, and LiveCodeBench (once adapted per [R3](#r3--supported-benchmarks))
cover all seven languages in [R4](#r4--supported-programming-languages). SWE-bench
does not:

- **SWE-bench Multilingual** covers C, C++, Go, Java, JavaScript, PHP, Ruby,
  Rust, and TypeScript. Of CERES's seven languages it provides **Java, Go, Rust, and
  Ruby** — there is no Racket or D coverage, and Python is provided by the
  original SWE-bench rather than the multilingual split.

Supported pairs:


|                       | Python    | Java | Go | Rust | Ruby | Racket | D   |
| --------------------- | --------- | ---- | -- | ---- | ---- | ------ | --- |
| MBPP (MultiPL-E)      | ✅         | ✅    | ✅  | ✅    | ✅    | ✅      | ✅   |
| HumanEval (MultiPL-E) | ✅         | ✅    | ✅  | ✅    | ✅    | ✅      | ✅   |
| LiveCodeBench (adapted) | ✅       | ✅    | ✅  | ✅    | ✅    | ✅      | ✅   |
| SWE-bench             | ✅ (orig.) | ✅    | ✅  | ✅    | ✅    | ❌      | ❌   |


**Proposed default:** each benchmark plugin declares its supported languages.
If the user requests any undeclared `(benchmark, language)` pair, CERES **MUST**
exit with an error before running (see [R13](#r13--user-selected-inputs)). Do
not run partial matrices or silently skip cells.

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
in [§5](#5-output-schema). `ceres_score` uses dataset-level \(C\) separately
from per-solution cohort stats ([§6](#6-ceres-score-ceres_score)).
