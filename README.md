# ceres-bench

CERES: a multi-aspect LLM code benchmark — **C**orrectness, **E**fficiency, **Re**adability, **S**tyle.
## Quick start

```bash
pip install -e '.[datasets,swebench]'
ceres build-images                      # one minimal image per language (docker/<lang>/Dockerfile)
ceres run --config path/to/config.yaml --dry-run   # validates config + (benchmark, language) pairs
ceres run --config path/to/config.yaml
```

Outputs under `results/`: `<run_id>.summary.json`, `<run_id>.per_task.json`, `<run_id>.solutions.jsonl`
(per-solution correctness + extracted metrics for `ceres reaggregate`), an append-only
`metrics.xlsx`, and `<run_id>/cache/` (generations, execution, measurement and analysis caches;
re-running the same config resumes from them).

## Layout

| Package | Role (registry) |
| --- | --- |
| `ceres/providers/` | endpoint types: prompt -> text (`openai_compatible`: chat + completion, retry/backoff; optional OpenAI Batch via `batch: true`) |
| `ceres/benchmarks/` | `humaneval`, `mbpp` (MultiPL-E), `livecodebench`, `swebench`, `evalperf` (efficiency on EvalPerf inputs; Python, Go, D, Racket) |
| `ceres/languages/` | python, java, go, rust, ruby, racket, d plugins + in-container analyzers (`assets/`) |
| `ceres/metrics/` | metric modules declaring group / unit / direction / languages |
| `ceres/runner/` | container runner + in-container harness (build, repeats, process-tree RSS) |
| `ceres/pipeline.py`, `aggregate.py`, `score.py` | stages 4-7, cohort stats, `ceres_score` |
| `ceres/reporters/` | JSON + xlsx |

Plugins are auto-discovered: add a module and a `@registry.<kind>.register("id")` decorator; no
existing module is edited.

## Notes and known gaps

* `evalperf` (opt-in via `benchmarks: [evalperf]`): efficiency from one run on the task's performance-exercising
  input, net of loading that input. A measurement timeout is recorded as `cpu_time_ms = execution.timeout_s`
  (`censored: true`), not as missing. Inputs are cached under `~/.cache/ceres/evalperf` (~530 MB).
  * Python: 118 tasks, correctness from the EvalPlus `+` tests (needs the rebuilt `ceres-python` image with numpy).
  * Go (99), D (96), Racket (112): the MultiPL-E task with the same HumanEval/MBPP index supplies prompt and base
    tests; a driver converts the JSON input to the signature's types and calls the function. Correctness also
    requires the EvalPlus `+` cases translated to JSON (`plus_tests.json`; same equality rule: atol/rtol for
    floats, set comparison where EvalPlus uses `set`). About 28-31k cases per language; dropped are cases the
    signature cannot express, Python-only semantics (negative indexing, `True == 1`, `None` vs `#f` in Racket,
    Racket inputs of a kind the base tests never use), discrete results on inputs inexact in D's 32-bit `float`,
    and tests whose expected values come from a reference function (Mbpp/88). Counts per task:
    `dataset.evalplus_cases`.
    Skipped: tasks missing from MultiPL-E, MultiPL-E tests that do not compile, and inputs that do not fit the
    signature (D tuples are fixed-arity). The reasons are listed in the cell's `dataset.skipped`.
  * Compare models within a language: times are not comparable across languages.

* Containers: no network, read-only rootfs, tmpfs scratch, uid 65534, all caps dropped, pid/memory/CPU/wall/output limits.
  Efficiency runs are serial, pinned via `execution.measure_cpuset`, with `repeats_per_solution` repeats and median reporting.
* No gold solutions are used anywhere (not in prompts, not for normalization). `normalization: absolute` (default in
  examples) needs nothing else: `ceres_score = -ln(quality-weighted pass@1)`, lower is better, 0 is ideal (spec §6.7).
  Alternatively score relative to a baseline model: run it first, then set `normalization: baseline_model` and `baseline: {run_id, endpoint_id}`.
  The score is the geometric mean of per-task model/baseline ratios over tasks both solved (spec §6).
  A baseline produced before `cpu_time_ms`/`extra_rss_mb` existed must be re-run.
* Efficiency is scored on `cpu_time_ms` (user+sys CPU minus an empty program's start-up on the same runtime and
  test framework) and `extra_rss_mb` (peak RSS above that empty program). `wall_time_ms`/`peak_rss_mb` are reported only.
* `languages: model` evaluates the model on every available language except Ruby, Rust and Java
  (currently Python, Go, Racket, D); benchmark × language pairs a benchmark does not support are skipped
  instead of rejected. The exclusion list is `MODEL_MODE_EXCLUDED` in `ceres/config.py`.
* Without a `benchmarks` key every registered benchmark except LiveCodeBench and SWE-bench runs
  (`DEFAULT_BENCHMARKS_EXCLUDED`); list them explicitly to include them.
* Every run writes `results/<run_id>.generations.jsonl`. `ceres run --config X.yaml --generations FILE` evaluates
  generations from such a file without calling any endpoint. One JSON object per line:
  `{"endpoint"?, "benchmark", "language", "task_id", "sample_index", "text"}`; without `endpoint` a record applies to
  every endpoint in the config. Endpoints' `mode` (chat/completion) still selects post-processing. Missing samples
  are reported and count as `generation_failed`.
* OpenAI Batch API: set `batch: true` on an `openai_compatible` endpoint (OpenAI `/v1` only; not vLLM). CERES uploads
  one JSONL per benchmark×language cell, creates a batch (`completion_window: 24h`), polls, then caches each
  completion. Re-running resumes an in-flight batch id from `results/<run_id>/cache/batches/`.
  Optional: `batch_poll_interval_s`, `batch_timeout_s`.
* Go style = `revive` (default rules) + one violation per line `gofmt` would rewrite.
* Cognitive complexity for Java, Go, D, Ruby (and Rust when `rust-code-analysis-cli` is missing) uses the built-in
  SonarSource-style calculator in `ceres/languages/assets/cc.py`; the analyzer actually used is recorded in
  `environment.readability_analyzer`. Racket reports `max_paren_nesting_depth` (`cognitive_complexity` is `null`).
* LiveCodeBench: only stdin/stdout problems are adapted; functional-format problems are skipped and counted in
  `dataset.skipped_functional`.
* SWE-bench: resolved rate via the official `swebench` harness (per-repo images); efficiency/readability/style
  deltas (I3) are not computed (`null`). Prompt is issue-only (no retrieval/agent scaffold).
* Dockerfiles have not been built in CI; linter/analyzer versions are pinned where possible and recorded at runtime.
