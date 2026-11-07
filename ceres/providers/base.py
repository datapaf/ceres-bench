from __future__ import annotations

import random
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from collections.abc import Callable
from typing import Any

import requests


@dataclass
class GenRequest:
    """Plain serializable request. Providers choose which shape to use."""
    prompt: str                       # completion-shaped prompt
    messages: list[dict[str, str]]    # chat-shaped prompt
    stop: list[str] = field(default_factory=list)
    params: dict[str, Any] = field(default_factory=dict)  # temperature, top_p, max_tokens, seed...


class RetryableError(Exception):
    pass


class Provider(ABC):
    """prompt -> raw completion text."""

    def __init__(self, cfg):
        self.cfg = cfg

    @abstractmethod
    def generate(self, req: GenRequest) -> str: ...

    def supports_batch(self) -> bool:
        """True when this endpoint should use generate_batch instead of per-request generate."""
        return False

    def generate_batch(self, items: list[tuple[str, GenRequest]], state: dict[str, Any] | None = None,
                       on_state: Callable[[dict[str, Any]], None] | None = None
                       ) -> tuple[dict[str, str | None], dict[str, Any]]:
        """Submit many requests as one job. `items` are `(custom_id, request)`.

        Returns `(results_by_custom_id, state)`. `state` is opaque and may be persisted so a
        crashed run can resume polling instead of re-submitting. `on_state` is called after
        submit (and on status changes) so the caller can flush `batch_id` before polling.
        Missing / failed ids map to None.
        """
        raise NotImplementedError(f"provider '{type(self).__name__}' does not support batch generation")

    def _retry(self, fn):
        """Bounded exponential backoff with jitter on 429/5xx/timeouts."""
        attempt = 0
        while True:
            try:
                return fn()
            except (RetryableError, requests.Timeout, requests.ConnectionError) as e:
                attempt += 1
                if attempt > self.cfg.max_retries:
                    raise RuntimeError(f"endpoint '{self.cfg.id}' failed after {attempt} attempts: {type(e).__name__}") from None
                time.sleep(min(60.0, 2 ** attempt) * (0.5 + random.random() / 2))
