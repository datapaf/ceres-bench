from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Iterable


def stable_hash(obj: Any, n: int = 24) -> str:
    data = json.dumps(obj, sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha256(data.encode()).hexdigest()[:n]


def file_fingerprint(paths: Iterable[Path], n: int = 24) -> str:
    """Content hash of host-mounted scripts so cache invalidates when they change."""
    digests: list[tuple[str, str]] = []
    for path in paths:
        p = Path(path)
        if not p.exists():
            continue
        files = sorted(f for f in p.rglob("*") if f.is_file()) if p.is_dir() else [p]
        for f in files:
            digests.append((f.name if p.is_file() else str(f.relative_to(p)).replace("\\", "/"),
                            hashlib.sha256(f.read_bytes()).hexdigest()))
    return stable_hash(digests, n=n)


def atomic_write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


class Cache:
    """Content-addressed JSON cache. Every pipeline stage uses its own namespace."""

    def __init__(self, root: Path):
        self.root = root

    def _path(self, ns: str, key: str) -> Path:
        return self.root / ns / key[:2] / f"{key}.json"

    def get(self, ns: str, key: str):
        p = self._path(ns, key)
        if p.exists():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                return None
        return None

    def put(self, ns: str, key: str, value) -> None:
        atomic_write_json(self._path(ns, key), value)

    def get_or_compute(self, ns: str, key: str, fn):
        hit = self.get(ns, key)
        if hit is not None:
            return hit
        val = fn()
        self.put(ns, key, val)
        return val
