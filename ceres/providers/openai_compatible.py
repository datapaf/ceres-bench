from __future__ import annotations

import json
import logging
import os
import time
from collections.abc import Callable
from typing import Any

import requests

from ..registry import providers
from .base import GenRequest, Provider, RetryableError

log = logging.getLogger("ceres")

# OpenAI Batch input limit (requests per file).
_MAX_BATCH_REQUESTS = 50_000
_TERMINAL = frozenset({"completed", "failed", "expired", "cancelled"})


@providers.register("openai_compatible")
class OpenAICompatible(Provider):
    """OpenAI-style /chat/completions and /completions (OpenAI, vLLM, TGI, Together, Ollama /v1, ...).

    With `batch: true` on the endpoint, uses the OpenAI Batch API (file upload + /v1/batches)
    instead of live per-request calls. Resume state is returned so the orchestrator can
    re-poll after a crash without re-billing a new batch.
    """

    def supports_batch(self) -> bool:
        return bool(getattr(self.cfg, "batch", False))

    def _auth_headers(self) -> dict[str, str]:
        h: dict[str, str] = {}
        if self.cfg.api_key_env:
            key = os.environ.get(self.cfg.api_key_env)
            if not key:
                raise RuntimeError(f"environment variable {self.cfg.api_key_env} is not set")
            h["Authorization"] = f"Bearer {key}"
        for name, env in self.cfg.headers.items():
            h[name] = os.environ.get(env, "")
        return h

    def _headers(self) -> dict[str, str]:
        return {**self._auth_headers(), "Content-Type": "application/json"}

    def _base(self) -> str:
        return self.cfg.base_url.rstrip("/")

    def _body(self, req: GenRequest) -> tuple[str, dict[str, Any]]:
        """Return (batch_url_path, request_body) for chat or completion."""
        body: dict[str, Any] = {"model": self.cfg.model, **req.params, **self.cfg.extra_body}
        # GPT-5 / o-series reject legacy max_tokens on chat completions.
        if "max_tokens" in body and "max_completion_tokens" not in body:
            model = str(body.get("model") or self.cfg.model).lower()
            if model.startswith(("gpt-5", "gpt-6", "o1", "o3", "o4")) or "/gpt-5" in model or "/gpt-6" in model:
                body["max_completion_tokens"] = body.pop("max_tokens")
        if self.cfg.mode == "chat":
            # MultiPL-E stops like "\nfunc" are for completion-mode continuations. In chat the
            # model often re-opens a fence and re-emits `func name(...)`; an API-side "\nfunc"
            # stop then yields a bare "```go" with no body. Fence extraction + Language.truncate
            # already enforce stops locally after the response arrives.
            body["messages"] = req.messages
            return "/v1/chat/completions", body
        body["prompt"] = req.prompt
        if req.stop:
            # vLLM treats "```" as a prompt suffix match and can return zero tokens; drop it.
            body["stop"] = [s for s in req.stop[:4] if s != "```"]
        return "/v1/completions", body

    @staticmethod
    def _text_from_response(mode: str, data: dict[str, Any]) -> str:
        choice = data["choices"][0]
        if mode != "chat":
            return choice.get("text") or ""
        msg = choice["message"]
        # Qwen3.5-style thinking: content may be empty while the completion lives in `reasoning`.
        return (msg.get("content") or msg.get("reasoning_content") or msg.get("reasoning") or "")

    def generate(self, req: GenRequest) -> str:
        path, body = self._body(req)
        url = f"{self._base()}{path}"

        def call() -> str:
            r = requests.post(url, json=body, headers=self._headers(), timeout=self.cfg.timeout_s)
            if r.status_code == 429 or r.status_code >= 500:
                raise RetryableError(str(r.status_code))
            if r.status_code >= 400:
                # never echo headers/credentials
                raise RuntimeError(f"endpoint '{self.cfg.id}' returned HTTP {r.status_code}: {r.text[:300]}")
            return self._text_from_response(self.cfg.mode, r.json())

        return self._retry(call)

    # ------------------------------------------------------------------ Batch API
    def generate_batch(self, items: list[tuple[str, GenRequest]], state: dict[str, Any] | None = None,
                       on_state: Callable[[dict[str, Any]], None] | None = None
                       ) -> tuple[dict[str, str | None], dict[str, Any]]:
        # Mutate `state` in place so a timeout / crash still leaves batch_id for resume.
        if state is None:
            state = {}
        if not items:
            return {}, state
        if len(items) > _MAX_BATCH_REQUESTS:
            raise RuntimeError(
                f"endpoint '{self.cfg.id}': batch has {len(items)} requests; OpenAI limit is {_MAX_BATCH_REQUESTS}"
            )
        paths = {self._body(req)[0] for _, req in items}
        if len(paths) != 1:
            raise RuntimeError(f"endpoint '{self.cfg.id}': mixed chat/completion modes in one batch")
        endpoint_path = next(iter(paths))

        if not state.get("batch_id"):
            self._submit_batch(items, endpoint_path, state)
            if on_state:
                on_state(state)
        results = self._await_batch(state, expected={cid for cid, _ in items}, on_state=on_state)
        return results, state

    def _submit_batch(self, items: list[tuple[str, GenRequest]], endpoint_path: str, state: dict[str, Any]) -> None:
        lines = []
        for cid, req in items:
            _, body = self._body(req)
            lines.append(json.dumps({
                "custom_id": cid,
                "method": "POST",
                "url": endpoint_path,
                "body": body,
            }, ensure_ascii=False))
        payload = ("\n".join(lines) + "\n").encode("utf-8")

        def upload():
            r = requests.post(
                f"{self._base()}/files",
                headers=self._auth_headers(),
                files={"file": ("ceres-batch.jsonl", payload, "application/jsonl")},
                data={"purpose": "batch"},
                timeout=max(self.cfg.timeout_s, 300.0),
            )
            if r.status_code == 429 or r.status_code >= 500:
                raise RetryableError(str(r.status_code))
            if r.status_code >= 400:
                raise RuntimeError(f"endpoint '{self.cfg.id}' file upload HTTP {r.status_code}: {r.text[:300]}")
            return r.json()["id"]

        file_id = self._retry(upload)

        def create():
            r = requests.post(
                f"{self._base()}/batches",
                headers=self._headers(),
                json={
                    "input_file_id": file_id,
                    "endpoint": endpoint_path,
                    "completion_window": self.cfg.batch_completion_window,
                },
                timeout=self.cfg.timeout_s,
            )
            if r.status_code == 429 or r.status_code >= 500:
                raise RetryableError(str(r.status_code))
            if r.status_code >= 400:
                raise RuntimeError(f"endpoint '{self.cfg.id}' create batch HTTP {r.status_code}: {r.text[:300]}")
            return r.json()

        batch = self._retry(create)
        log.info("  batch submitted: id=%s file=%s n=%d endpoint=%s", batch["id"], file_id, len(items), endpoint_path)
        state.update({
            "batch_id": batch["id"],
            "input_file_id": file_id,
            "endpoint": endpoint_path,
            "n": len(items),
        })


    def _await_batch(self, state: dict[str, Any], expected: set[str],
                     on_state: Callable[[dict[str, Any]], None] | None = None) -> dict[str, str | None]:
        batch_id = state["batch_id"]
        deadline = time.monotonic() + float(self.cfg.batch_timeout_s)
        interval = float(self.cfg.batch_poll_interval_s)
        last_status = None

        while True:
            def get_batch():
                r = requests.get(f"{self._base()}/batches/{batch_id}", headers=self._headers(),
                                 timeout=self.cfg.timeout_s)
                if r.status_code == 429 or r.status_code >= 500:
                    raise RetryableError(str(r.status_code))
                if r.status_code >= 400:
                    raise RuntimeError(f"endpoint '{self.cfg.id}' get batch HTTP {r.status_code}: {r.text[:300]}")
                return r.json()

            batch = self._retry(get_batch)
            status = batch.get("status")
            if status != last_status:
                counts = batch.get("request_counts") or {}
                log.info("  batch %s status=%s completed=%s failed=%s total=%s",
                         batch_id, status, counts.get("completed"), counts.get("failed"), counts.get("total"))
                last_status = status
            state["status"] = status
            state["output_file_id"] = batch.get("output_file_id")
            state["error_file_id"] = batch.get("error_file_id")
            if on_state:
                on_state(state)

            if status in _TERMINAL:
                if status != "completed":
                    raise RuntimeError(
                        f"endpoint '{self.cfg.id}' batch {batch_id} ended with status={status}"
                        + (f" errors={batch.get('errors')}" if batch.get("errors") else "")
                    )
                return self._download_results(state, expected)

            if time.monotonic() >= deadline:
                raise RuntimeError(
                    f"endpoint '{self.cfg.id}' batch {batch_id} still {status} after "
                    f"{self.cfg.batch_timeout_s}s; re-run to resume polling"
                )
            time.sleep(interval)

    def _download_file(self, file_id: str) -> str:
        def call():
            r = requests.get(
                f"{self._base()}/files/{file_id}/content",
                headers=self._auth_headers(),
                timeout=max(self.cfg.timeout_s, 300.0),
            )
            if r.status_code == 429 or r.status_code >= 500:
                raise RetryableError(str(r.status_code))
            if r.status_code >= 400:
                raise RuntimeError(f"endpoint '{self.cfg.id}' download {file_id} HTTP {r.status_code}: {r.text[:300]}")
            return r.text

        return self._retry(call)

    def _download_results(self, state: dict[str, Any], expected: set[str]) -> dict[str, str | None]:
        out: dict[str, str | None] = {cid: None for cid in expected}
        for file_id in (state.get("output_file_id"), state.get("error_file_id")):
            if not file_id:
                continue
            for n, line in enumerate(self._download_file(file_id).splitlines(), 1):
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError as e:
                    log.warning("  batch output line %d: bad JSON (%s)", n, e)
                    continue
                cid = row.get("custom_id")
                if cid not in out:
                    continue
                err = row.get("error")
                resp = row.get("response") or {}
                if err or resp.get("status_code", 200) >= 400:
                    log.warning("  batch item %s failed: %s", cid, err or resp.get("status_code"))
                    continue
                body = resp.get("body") or {}
                try:
                    text = self._text_from_response(self.cfg.mode, body)
                except (KeyError, IndexError, TypeError) as e:
                    log.warning("  batch item %s: unreadable response (%s)", cid, e)
                    continue
                out[cid] = text if text and text.strip() else None
        missing = sum(1 for v in out.values() if v is None)
        if missing:
            log.warning("  batch %s: %d/%d samples missing or failed", state.get("batch_id"), missing, len(out))
        return out
