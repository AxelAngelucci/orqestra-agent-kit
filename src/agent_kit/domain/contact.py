"""Customer record shared between the CRM port and the agent tools."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class Contact:
    """A customer or prospect.

    ``id`` is assigned by the CRM (``None`` before the first upsert). At least one
    of ``phone`` or ``email`` is required because ports look contacts up by either.
    ``stage`` is the CRM pipeline stage; ``attributes`` holds integration-specific
    fields that must survive a round trip.
    """

    name: str
    id: str | None = None
    phone: str | None = None
    email: str | None = None
    stage: str = "new"
    labels: list[str] = field(default_factory=list)
    attributes: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.phone and not self.email:
            raise ValueError("contact requires a phone or email")


__all__ = ["Contact"]
