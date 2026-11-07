"""YAML run configuration (R13): schema, validation, redaction."""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from . import registry
from .score import DEFAULT_SCALES

NORMALIZATIONS = ("none", "baseline_model", "absolute")

# `languages: model` evaluates an LLM on every available language except these.
MODEL_MODE = "model"
MODEL_MODE_EXCLUDED = ("ruby", "rust", "java")
# Benchmarks run when the config omits `benchmarks`: every registered one except these.
DEFAULT_BENCHMARKS_EXCLUDED = ("livecodebench", "swebench", "evalperf")


class ConfigError(Exception):
    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("invalid configuration:\n  - " + "\n  - ".join(errors))


@dataclass
class EndpointCfg:
    id: str
    type: str
    model: str
    base_url: str = ""
    api_key_env: str | None = None
    mode: str = "chat"  # "chat" | "completion" (request shape)
    concurrency: int = 4
    timeout_s: float = 120.0
    max_retries: int = 5
    headers: dict[str, str] = field(default_factory=dict)  # values are env-var names
    extra_body: dict[str, Any] = field(default_factory=dict)  # provider-specific request fields, e.g. chat_template_kwargs
    # OpenAI Batch API (openai_compatible only): half-price async generation, up to 24h.
    batch: bool = False
    batch_completion_window: str = "24h"
    batch_poll_interval_s: float = 30.0
    batch_timeout_s: float = 86400.0  # wall-clock wait for the batch to finish


@dataclass
class ExecCfg:
    concurrency: int = 4
    timeout_s: int = 30
    memory_mb: int = 1024
    cpus: float = 1.0
    pids: int = 256
    output_limit_kb: int = 256
    measure_cpuset: str | None = None  # pinned CPUs for efficiency runs, e.g. "0"
    runtime: str = "docker"
    images: dict[str, str] = field(default_factory=dict)  # language -> image override


@dataclass
class Config:
    run_id: str
    endpoints: list[EndpointCfg]
    benchmarks: list[str]
    languages: list[str]
    language_mode: str = "explicit"  # "model" when the config said `languages: model`
    samples_per_task: int = 1
    repeats_per_solution: int = 5
    decoding: dict[str, Any] = field(default_factory=lambda: {"temperature": 0.2, "top_p": 0.95, "max_tokens": 1024})
    normalization: str = "none"
    ceres_score: dict[str, Any] = field(default_factory=lambda: {
        "weights": {"efficiency": 1, "readability": 1, "style": 1},
        "min_cohort_n": 10,
        "sub_score_cap": 1.25,
    })
    baseline: dict[str, str] | None = None
    pass_k: list[int] | None = None
    execution: ExecCfg = field(default_factory=ExecCfg)
    max_tasks: int | None = None  # debugging aid: limit tasks per benchmark
    dataset_revisions: dict[str, str] = field(default_factory=dict)
    results_dir: str = "results"
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def effective_pass_k(self) -> list[int]:
        ks = self.pass_k or sorted({1, self.samples_per_task})
        return [k for k in ks if k <= self.samples_per_task]

    def redacted(self) -> dict[str, Any]:
        """Effective config for output metadata. Only env-var *names* are kept."""
        d = copy.deepcopy(self.raw)
        for ep in d.get("endpoints", []):
            ep.pop("api_key", None)
        return d


def _take(d: dict, cls, errors: list[str], where: str):
    known = set(cls.__dataclass_fields__)
    unknown = set(d) - known
    if unknown:
        errors.append(f"{where}: unknown keys {sorted(unknown)}")
    return {k: v for k, v in d.items() if k in known}


def parse(raw: dict[str, Any]) -> Config:
    errors: list[str] = []
    if not isinstance(raw, dict):
        raise ConfigError(["top-level YAML must be a mapping"])
    for req in ("run_id", "endpoints", "languages"):
        if req not in raw:
            errors.append(f"missing required key '{req}'")
    if errors:
        raise ConfigError(errors)

    top_known = {f for f in Config.__dataclass_fields__} - {"raw", "language_mode"}
    unknown = set(raw) - top_known
    if unknown:
        errors.append(f"unknown top-level keys {sorted(unknown)}")

    eps: list[EndpointCfg] = []
    for i, e in enumerate(raw.get("endpoints") or []):
        if "api_key" in e:
            errors.append(f"endpoints[{i}]: inline 'api_key' is forbidden; use api_key_env")
            continue
        kw = _take(e, EndpointCfg, errors, f"endpoints[{i}]")
        try:
            eps.append(EndpointCfg(**kw))
        except TypeError as ex:
            errors.append(f"endpoints[{i}]: {ex}")
    ids = [e.id for e in eps]
    if len(ids) != len(set(ids)):
        errors.append("endpoint ids must be unique")
    for e in eps:
        if not registry.providers.has(e.type):
            errors.append(f"endpoint '{e.id}': unknown type '{e.type}' (available: {registry.providers.keys()})")
        if e.mode not in ("chat", "completion"):
            errors.append(f"endpoint '{e.id}': mode must be 'chat' or 'completion'")
        if e.batch:
            if e.type != "openai_compatible":
                errors.append(f"endpoint '{e.id}': batch=true requires type openai_compatible")
            if e.batch_completion_window != "24h":
                errors.append(f"endpoint '{e.id}': batch_completion_window must be '24h' (OpenAI only supports 24h)")
            if e.batch_poll_interval_s <= 0:
                errors.append(f"endpoint '{e.id}': batch_poll_interval_s must be > 0")
            if e.batch_timeout_s <= 0:
                errors.append(f"endpoint '{e.id}': batch_timeout_s must be > 0")

    ex = ExecCfg(**_take(raw.get("execution") or {}, ExecCfg, errors, "execution"))

    cfg_kw = {k: v for k, v in raw.items() if k in top_known and k not in ("endpoints", "execution")}
    if "benchmarks" not in raw:
        cfg_kw["benchmarks"] = [b for b in registry.benchmarks.keys() if b not in DEFAULT_BENCHMARKS_EXCLUDED]
    if raw.get("languages") == MODEL_MODE:
        cfg_kw["language_mode"] = MODEL_MODE
        cfg_kw["languages"] = [l for l in registry.languages.keys() if l not in MODEL_MODE_EXCLUDED]
    elif not isinstance(raw.get("languages"), list):
        errors.append(f"languages must be a list or '{MODEL_MODE}'")
    cfg_kw["execution"] = ex
    cfg_kw["endpoints"] = eps
    try:
        cfg = Config(**cfg_kw, raw=raw)
    except TypeError as e:
        raise ConfigError(errors + [str(e)])

    if cfg.repeats_per_solution < 3:
        errors.append("repeats_per_solution must be >= 3 (R7)")
    if cfg.samples_per_task < 1:
        errors.append("samples_per_task must be >= 1")
    if cfg.normalization not in NORMALIZATIONS:
        errors.append(f"normalization must be one of {NORMALIZATIONS}")
    if cfg.normalization == "baseline_model":
        b = cfg.baseline or {}
        if not b.get("run_id") or not b.get("endpoint_id"):
            errors.append("normalization 'baseline_model' requires baseline.run_id and baseline.endpoint_id")
        else:
            p = Path(cfg.results_dir) / f"{b['run_id']}.per_task.json"
            if not p.exists():
                errors.append(f"baseline artifact not found: {p}")
    for k in cfg.ceres_score.get("weights", {}):
        if k not in ("efficiency", "readability", "style"):
            errors.append(f"ceres_score.weights: unknown group '{k}'")
    for k, v in (cfg.ceres_score.get("scales") or {}).items():
        if k not in DEFAULT_SCALES or not isinstance(v, (int, float)) or v <= 0:
            errors.append(f"ceres_score.scales.{k}: must be a known metric with a positive value")
    if any(w < 0 for w in cfg.ceres_score.get("weights", {}).values()):
        errors.append("ceres_score.weights must be non-negative")
    if errors:
        raise ConfigError(errors)
    return cfg


def load(path: str | Path) -> Config:
    with open(path, "r", encoding="utf-8") as f:
        return parse(yaml.safe_load(f))


def validate_matrix(cfg: Config) -> list[tuple[str, str]]:
    """Return the resolved (benchmark, language) pairs or raise ConfigError listing every bad pair."""
    errors: list[str] = []
    pairs: list[tuple[str, str]] = []
    for b in cfg.benchmarks:
        if not registry.benchmarks.has(b):
            errors.append(f"unknown benchmark '{b}' (available: {registry.benchmarks.keys()})")
    for l in cfg.languages:
        if not registry.languages.has(l):
            errors.append(f"unknown language '{l}' (available: {registry.languages.keys()})")
    if not errors:
        for b in cfg.benchmarks:
            bm = registry.benchmarks.get(b)
            for l in cfg.languages:
                reason = bm.unsupported_reason(l)
                if reason and (cfg.language_mode == MODEL_MODE or "benchmarks" not in cfg.raw):
                    continue                      # implicit selections skip unsupported pairs instead of failing
                if reason:
                    errors.append(f"invalid pair {b} + {l}: {reason}")
                else:
                    pairs.append((b, l))
    if errors:
        raise ConfigError(errors)
    return pairs
