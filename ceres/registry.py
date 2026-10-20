"""Generic plugin registries with automatic module discovery.

Adding a plugin = dropping a module into the relevant package and decorating
the class with ``@<registry>.register("id")``. No existing module is edited.
"""
from __future__ import annotations

import importlib
import pkgutil
from typing import Callable, Generic, TypeVar

T = TypeVar("T")


class Registry(Generic[T]):
    def __init__(self, kind: str, package: str):
        self.kind = kind
        self.package = package
        self._items: dict[str, T] = {}
        self._loaded = False

    def register(self, key: str) -> Callable[[T], T]:
        def deco(obj: T) -> T:
            self._items[key] = obj
            return obj

        return deco

    def _load(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        pkg = importlib.import_module(self.package)
        for mod in pkgutil.iter_modules(pkg.__path__):
            if not mod.name.startswith("_"):
                importlib.import_module(f"{self.package}.{mod.name}")

    def get(self, key: str) -> T:
        self._load()
        if key not in self._items:
            raise KeyError(f"unknown {self.kind} '{key}'; available: {sorted(self._items)}")
        return self._items[key]

    def has(self, key: str) -> bool:
        self._load()
        return key in self._items

    def keys(self) -> list[str]:
        self._load()
        return sorted(self._items)

    def items(self):
        self._load()
        return self._items.items()


providers = Registry("provider", "ceres.providers")
benchmarks = Registry("benchmark", "ceres.benchmarks")
languages = Registry("language", "ceres.languages")
metrics = Registry("metric", "ceres.metrics")
