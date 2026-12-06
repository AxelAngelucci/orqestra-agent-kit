"""Scheduler port: deferred follow-ups and reminders."""

from __future__ import annotations

from datetime import datetime
from typing import Protocol, runtime_checkable

from agent_kit.domain.scheduling import ScheduledJob


@runtime_checkable
class Scheduler(Protocol):
    """Persists jobs for the worker (follow-up ladder from ``Settings``)."""

    async def schedule(self, at: datetime, job: ScheduledJob) -> None:
        """Schedule ``job`` to run at ``at`` (which wins over ``job.due``)."""
        ...

    async def due(self, now: datetime) -> list[ScheduledJob]:
        """Claim and return the jobs due at or before ``now``.

        Each job is returned at most once: implementations must not hand the same
        job to two workers.
        """
        ...


__all__ = ["Scheduler"]
