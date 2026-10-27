from __future__ import annotations

import os

import requests

from ..registry import providers
from .base import GenRequest, Provider, RetryableError


@providers.register("openai_compatible")
class OpenAICompatible(Provider):
    """OpenAI-style /chat/completions and /completions (OpenAI, vLLM, TGI, Together, Ollama /v1, ...)."""

    def _headers(self) -> dict[str, str]:
        h = {"Content-Type": "application/json"}
        if self.cfg.api_key_env:
            key = os.environ.get(self.cfg.api_key_env)
            if not key:
                raise RuntimeError(f"environment variable {self.cfg.api_key_env} is not set")
            h["Authorization"] = f"Bearer {key}"
        for name, env in self.cfg.headers.items():
            h[name] = os.environ.get(env, "")
        return h

    def generate(self, req: GenRequest) -> str:
        base = self.cfg.base_url.rstrip("/")
        body = {"model": self.cfg.model, **req.params, **self.cfg.extra_body}
        if self.cfg.mode == "chat":
            url, body["messages"] = f"{base}/chat/completions", req.messages
            # MultiPL-E stops like "\nfunc" are for completion-mode continuations. In chat the
            # model often re-opens a fence and re-emits `func name(...)`; an API-side "\nfunc"
            # stop then yields a bare "```go" with no body. Fence extraction + Language.truncate
            # already enforce stops locally after the response arrives.
        else:
            url, body["prompt"] = f"{base}/completions", req.prompt
            if req.stop:
                # vLLM treats "```" as a prompt suffix match and can return zero tokens; drop it.
                body["stop"] = [s for s in req.stop[:4] if s != "```"]

        def call() -> str:
            r = requests.post(url, json=body, headers=self._headers(), timeout=self.cfg.timeout_s)
            if r.status_code == 429 or r.status_code >= 500:
                raise RetryableError(str(r.status_code))
            if r.status_code >= 400:
                # never echo headers/credentials
                raise RuntimeError(f"endpoint '{self.cfg.id}' returned HTTP {r.status_code}: {r.text[:300]}")
            choice = r.json()["choices"][0]
            if self.cfg.mode != "chat":
                return choice["text"] or ""
            msg = choice["message"]
            # Qwen3.5-style thinking: content may be empty while the completion lives in `reasoning`.
            return (msg.get("content") or msg.get("reasoning_content") or msg.get("reasoning") or "")

        return self._retry(call)
