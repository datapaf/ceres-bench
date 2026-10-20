# ceres-bench

CERES: a multi-aspect LLM code benchmark — **C**orrectness, **E**fficiency, **Re**adability, **S**tyle.
See [SPEC.md](SPEC.md) for the authoritative specification.

## Quick start

```bash
pip install -e '.[datasets,swebench]'
ceres build-images                      # one minimal image per language (docker/<lang>/Dockerfile)
export CERES_QWEN_API_KEY=...           # credentials are read from env, never stored
ceres run --config examples/run.yaml --dry-run   # validates config + (benchmark, language) pairs
ceres run --config examples/run.yaml
```

Outputs under `results/`: `<run_id>.summary.json`, `<run_id>.per_task.json`, an append-only
`metrics.xlsx`, and `<run_id>/cache/` (generations, execution, measurement and analysis caches;
re-running the same config resumes from them).

## Layout

| Package | Role (registry) |
| --- | --- |
| `ceres/providers/` | endpoint types: prompt -> text (`openai_compatible`: chat + completion, retry/backoff) |
| `ceres/benchmarks/` | `humaneval`, `mbpp` (MultiPL-E), `livecodebench`, `swebench` |
| `ceres/languages/` | python, java, rust, ruby, racket, d plugins + in-container analyzers (`assets/`) |
| `ceres/metrics/` | metric modules declaring group / unit / direction / languages |
| `ceres/runner/` | container runner + in-container harness (build, repeats, process-tree RSS) |
| `ceres/pipeline.py`, `aggregate.py`, `score.py` | stages 4-7, cohort stats, `ceres_score` |
| `ceres/reporters/` | JSON + xlsx |

Plugins are auto-discovered: add a module and a `@registry.<kind>.register("id")` decorator; no
existing module is edited.

## Notes and known gaps

* Containers: no network, read-only rootfs, tmpfs scratch, uid 65534, all caps dropped, pid/memory/CPU/wall/output limits.
  Efficiency runs are serial, pinned via `execution.measure_cpuset`, with `repeats_per_solution` repeats and median reporting.
* Reference-solution normalization: HumanEval/Python gold solutions are pulled from `openai_humaneval`;
  MultiPL-E has no gold code for other languages/MBPP, so supply `references/<benchmark>/<language>.jsonl`
  (`{"task_id", "region"}` per line). Missing references make `ceres_score` `null` (`missing_inputs`).
  Reference values must be > 0 (spec §6.2), so a zero-violation reference also yields `null`.
* Cognitive complexity for Java, D, Ruby (and Rust when `rust-code-analysis-cli` is missing) uses the built-in
  SonarSource-style calculator in `ceres/languages/assets/cc.py`; the analyzer actually used is recorded in
  `environment.readability_analyzer`. Racket reports `max_paren_nesting_depth` (`cognitive_complexity` is `null`).
* LiveCodeBench: only stdin/stdout problems are adapted; functional-format problems are skipped and counted in
  `dataset.skipped_functional`.
* SWE-bench: resolved rate via the official `swebench` harness (per-repo images); efficiency/readability/style
  deltas (I3) are not computed (`null`). Prompt is issue-only (no retrieval/agent scaffold).
* Dockerfiles have not been built in CI; linter/analyzer versions are pinned where possible and recorded at runtime.
