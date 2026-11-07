"""OpenAI Batch API path for openai_compatible endpoints."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from ceres import config
from ceres.providers.base import GenRequest
from ceres.providers.openai_compatible import OpenAICompatible
from ceres.util import Cache


def _ep(**kw):
    base = dict(
        id="oai", type="openai_compatible", model="gpt-5.4-nano",
        base_url="https://api.openai.com/v1", api_key_env="OPENAI_API_KEY",
        mode="chat", batch=True, batch_poll_interval_s=0.01, batch_timeout_s=5.0,
        timeout_s=30.0, max_retries=1, concurrency=1, headers={}, extra_body={},
        batch_completion_window="24h",
    )
    base.update(kw)
    return SimpleNamespace(**base)


def test_config_batch_rules():
    from ceres import registry
    from ceres.providers.base import Provider

    @registry.providers.register("not_openai")
    class _NotOpenAI(Provider):
        def generate(self, req):
            return ""

    good = config.parse({
        "run_id": "t", "benchmarks": ["humaneval"], "languages": ["python"],
        "repeats_per_solution": 5,
        "endpoints": [{"id": "e", "type": "openai_compatible", "model": "m",
                       "base_url": "https://api.openai.com/v1", "batch": True}],
    })
    assert good.endpoints[0].batch is True

    with pytest.raises(config.ConfigError, match="batch=true requires"):
        config.parse({
            "run_id": "t", "benchmarks": ["humaneval"], "languages": ["python"],
            "repeats_per_solution": 5,
            "endpoints": [{"id": "e", "type": "not_openai", "model": "m", "batch": True}],
        })

    with pytest.raises(config.ConfigError, match="batch_completion_window"):
        config.parse({
            "run_id": "t", "benchmarks": ["humaneval"], "languages": ["python"],
            "repeats_per_solution": 5,
            "endpoints": [{"id": "e", "type": "openai_compatible", "model": "m",
                           "batch": True, "batch_completion_window": "48h"}],
        })


def test_generate_batch_submit_poll_download(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "placeholder")
    calls: list[tuple] = []
    statuses = iter([
        {"id": "batch_1", "status": "in_progress", "request_counts": {"completed": 0, "failed": 0, "total": 2},
         "output_file_id": None, "error_file_id": None},
        {"id": "batch_1", "status": "completed", "request_counts": {"completed": 2, "failed": 0, "total": 2},
         "output_file_id": "file-out", "error_file_id": None},
    ])
    out_jsonl = "\n".join([
        json.dumps({"custom_id": "a", "response": {"status_code": 200, "body": {
            "choices": [{"message": {"content": "code_a"}}]}}, "error": None}),
        json.dumps({"custom_id": "b", "response": {"status_code": 200, "body": {
            "choices": [{"message": {"content": "code_b"}}]}}, "error": None}),
    ]) + "\n"

    class FakeResp:
        def __init__(self, status_code, payload=None, text=""):
            self.status_code = status_code
            self._payload = payload
            self.text = text if text or payload is None else json.dumps(payload)

        def json(self):
            return self._payload

    def fake_post(url, **kw):
        calls.append(("POST", url, kw))
        if url.endswith("/files"):
            return FakeResp(200, {"id": "file-in"})
        if url.endswith("/batches"):
            body = kw["json"]
            assert body["endpoint"] == "/v1/chat/completions"
            assert body["input_file_id"] == "file-in"
            assert body["completion_window"] == "24h"
            return FakeResp(200, {"id": "batch_1"})
        raise AssertionError(url)

    def fake_get(url, **kw):
        calls.append(("GET", url, kw))
        if "/batches/batch_1" in url:
            return FakeResp(200, next(statuses))
        if url.endswith("/files/file-out/content"):
            return FakeResp(200, text=out_jsonl)
        raise AssertionError(url)

    monkeypatch.setattr("ceres.providers.openai_compatible.requests.post", fake_post)
    monkeypatch.setattr("ceres.providers.openai_compatible.requests.get", fake_get)

    p = OpenAICompatible(_ep())
    items = [
        ("a", GenRequest(prompt="", messages=[{"role": "user", "content": "p1"}], params={"max_tokens": 64})),
        ("b", GenRequest(prompt="", messages=[{"role": "user", "content": "p2"}], params={"max_tokens": 64})),
    ]
    persisted = []
    results, state = p.generate_batch(items, state={}, on_state=persisted.append)
    assert results == {"a": "code_a", "b": "code_b"}
    assert state["batch_id"] == "batch_1"
    assert state["status"] == "completed"
    assert persisted and persisted[0]["batch_id"] == "batch_1"

    # uploaded JSONL has both custom ids
    upload = next(c for c in calls if c[0] == "POST" and c[1].endswith("/files"))
    raw = upload[2]["files"]["file"][1].decode()
    assert "\"custom_id\": \"a\"" in raw and "\"custom_id\": \"b\"" in raw


def test_generate_batch_resumes_without_reupload(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "placeholder")
    posts = []

    class FakeResp:
        def __init__(self, status_code, payload=None, text=""):
            self.status_code = status_code
            self._payload = payload
            self.text = text if text or payload is None else json.dumps(payload)

        def json(self):
            return self._payload

    def fake_post(url, **kw):
        posts.append(url)
        raise AssertionError("must not re-submit")

    def fake_get(url, **kw):
        if "/batches/batch_resume" in url:
            return FakeResp(200, {"id": "batch_resume", "status": "completed",
                                  "output_file_id": "file-out", "error_file_id": None,
                                  "request_counts": {"completed": 1, "failed": 0, "total": 1}})
        if url.endswith("/files/file-out/content"):
            return FakeResp(200, text=json.dumps({
                "custom_id": "x",
                "response": {"status_code": 200, "body": {"choices": [{"message": {"content": "ok"}}]}},
                "error": None,
            }) + "\n")
        raise AssertionError(url)

    monkeypatch.setattr("ceres.providers.openai_compatible.requests.post", fake_post)
    monkeypatch.setattr("ceres.providers.openai_compatible.requests.get", fake_get)

    p = OpenAICompatible(_ep())
    results, state = p.generate_batch(
        [("x", GenRequest(prompt="", messages=[{"role": "user", "content": "p"}], params={}))],
        state={"batch_id": "batch_resume", "input_file_id": "file-old"},
    )
    assert results == {"x": "ok"} and not posts and state["status"] == "completed"


def test_orchestrator_batch_uses_cache(tmp_path, monkeypatch):
    """End-to-end-ish: batch path fills the generations cache; second call is free."""
    from ceres import orchestrator, registry
    from ceres.benchmarks.base import Benchmark, Task
    from ceres.providers.base import Provider

    @registry.providers.register("batch_fake")
    class BatchFake(Provider):
        calls = 0

        def supports_batch(self):
            return True

        def generate(self, req):
            raise AssertionError("live generate must not be used")

        def generate_batch(self, items, state=None, on_state=None):
            BatchFake.calls += 1
            if on_state:
                state = state or {}
                state["batch_id"] = "b1"
                on_state(state)
            return {cid: f"```python\n    return 1  # {cid}\n```" for cid, _ in items}, state or {"batch_id": "b1"}

    @registry.benchmarks.register("tiny_batch")
    class TinyBatch(Benchmark):
        id, languages = "tiny_batch", ("python",)

        def load(self, language, revision=None, limit=None):
            t = Task("t0", "def t0(x):\n", "\nassert t0(1)==2\n", "def t0(x):\n", "prompt", ["\ndef "])
            return [t], {"revision": "r", "hash": "h"}

    class DummyRunner:
        def __init__(self, *a, **k):
            pass

    monkeypatch.setattr(orchestrator, "ContainerRunner", DummyRunner)
    monkeypatch.setattr(orchestrator, "Evaluator", lambda *a, **k: SimpleNamespace())

    # batch=true is openai_compatible-only in config; BatchFake.supports_batch() drives the path.
    cfg = config.parse({
        "run_id": "batch-e2e", "results_dir": str(tmp_path),
        "benchmarks": ["tiny_batch"], "languages": ["python"],
        "endpoints": [{"id": "bf", "type": "batch_fake", "model": "m", "mode": "chat"}],
        "samples_per_task": 2, "repeats_per_solution": 3,
    })

    orch = orchestrator.Orchestrator(cfg)
    orch.cache = Cache(tmp_path / "cache")
    bench = registry.benchmarks.get("tiny_batch")()
    lang = registry.languages.get("python")()
    tasks, _ = bench.load("python")
    out1 = orch._generate_texts(cfg.endpoints[0], bench, lang, tasks)
    assert BatchFake.calls == 1 and len(out1) == 2 and all(out1.values())
    out2 = orch._generate_texts(cfg.endpoints[0], bench, lang, tasks)
    assert BatchFake.calls == 1 and out2 == out1
