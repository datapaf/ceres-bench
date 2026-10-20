from __future__ import annotations

from abc import ABC, abstractmethod


class Metric(ABC):
    """solution record + run -> numeric value. Declares group, unit, direction, languages (R2, §10)."""
    name: str = ""
    group: str = ""            # correctness | efficiency | readability | style
    unit: str = ""
    direction: str = "lower"   # lower | higher is better
    languages: tuple[str, ...] | None = None  # None = all

    @classmethod
    def supports(cls, language: str) -> bool:
        return cls.languages is None or language in cls.languages

    @abstractmethod
    def extract(self, sol: dict) -> float | None:
        """None = not measured / not applicable (never 0)."""
