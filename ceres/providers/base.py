from __future__ import annotations

import random
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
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
