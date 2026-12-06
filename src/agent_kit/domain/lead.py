"""Lead qualification produced by the qualifier subagent."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class Temperature(StrEnum):
    """Sales temperature derived from the qualification score."""

    HOT = "hot"
    WARM = "warm"
    COLD = "cold"


HOT_THRESHOLD = 70
WARM_THRESHOLD = 40


def temperature_for_score(score: int) -> Temperature:
    """Map a 0-100 qualification score to a temperature.

    ``>= 70`` is hot, ``>= 40`` is warm, everything else is cold.
    """
    if not 0 <= score <= 100:
        raise ValueError(f"score must be between 0 and 100, got {score}")
    if score >= HOT_THRESHOLD:
        return Temperature.HOT
    if score >= WARM_THRESHOLD:
        return Temperature.WARM
    return Temperature.COLD


@dataclass(frozen=True, slots=True)
class LeadCriteria:
    """The four qualification criteria tracked for every lead."""

    need: str = ""
    budget: str = ""
    urgency: str = ""
    decision_maker: str = ""


@dataclass(frozen=True, slots=True)
class LeadQualification:
    """Structured qualification of a lead, ready to be stored in the CRM."""

    intention: str
    criteria: LeadCriteria
    score: int
    temperature: Temperature
    suggested_stage: str
    missing: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not 0 <= self.score <= 100:
            raise ValueError(f"score must be between 0 and 100, got {self.score}")

    @classmethod
    def from_score(
        cls,
        *,
        intention: str,
        criteria: LeadCriteria,
        score: int,
        suggested_stage: str,
        missing: list[str] | None = None,
    ) -> LeadQualification:
        """Build a qualification deriving ``temperature`` from ``score``."""
        return cls(
            intention=intention,
            criteria=criteria,
            score=score,
            temperature=temperature_for_score(score),
            suggested_stage=suggested_stage,
            missing=list(missing) if missing is not None else [],
        )


__all__ = [
    "HOT_THRESHOLD",
    "WARM_THRESHOLD",
    "LeadCriteria",
    "LeadQualification",
    "Temperature",
    "temperature_for_score",
]
