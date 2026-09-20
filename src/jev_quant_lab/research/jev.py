from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any


@dataclass
class ProbabilisticDecision:
    value: Any
    probabilities: dict[str, float]
    confidence: float


class JevAdapter(ABC):
    """Boundary around TypeSafe Jev.

    The public launch material describes typed Noul/Choice/Score decisions but the user's
    exact early-access API contract is intentionally not guessed in this scaffold.
    """

    @abstractmethod
    def choice(self, state: dict, question: str, options: list[str]) -> ProbabilisticDecision:
        raise NotImplementedError

    @abstractmethod
    def score(self, state: dict, question: str, levels: list[str]) -> ProbabilisticDecision:
        raise NotImplementedError

    @abstractmethod
    def noul(self, state: dict, question: str) -> ProbabilisticDecision:
        raise NotImplementedError


class MockJevAdapter(JevAdapter):
    def choice(self, state: dict, question: str, options: list[str]) -> ProbabilisticDecision:
        p = 1.0 / max(len(options), 1)
        return ProbabilisticDecision(options[0], {x: p for x in options}, 0.25)

    def score(self, state: dict, question: str, levels: list[str]) -> ProbabilisticDecision:
        mid = levels[len(levels) // 2]
        p = 1.0 / max(len(levels), 1)
        return ProbabilisticDecision(mid, {x: p for x in levels}, 0.25)

    def noul(self, state: dict, question: str) -> ProbabilisticDecision:
        return ProbabilisticDecision(True, {"yes": 0.5, "no": 0.5}, 0.25)
