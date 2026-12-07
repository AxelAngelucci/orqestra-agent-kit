"""AuditLog port: append-only record of everything the agent does."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from agent_kit.domain.audit import AuditEvent


@runtime_checkable
class AuditLog(Protocol):
    """Sink for audit events (logs, Postgres, LangSmith-less tracing...).

    ``record`` is all a deployment has to implement. Two capabilities are **optional**
    and detected with ``getattr`` by the modules that need them, so a sink without
    durable data stays a valid adapter:

    ``delete_older_than(cutoff)``
        Delete the events recorded strictly before ``cutoff`` and return how many rows
        were removed. The retention duty (``guardrails/data/retention.py``) uses it and
        reports a sink without it as skipped.
    ``read_since(moment, *, event_type=None) -> list[AuditEvent]``
        Return the events recorded at or after ``moment``, oldest first, optionally
        filtered by type. ``GET /health`` (the persisted worker heartbeat) and the
        handoff review (``guardrails/evals/review.py``) use it; an append-only sink that
        cannot be read reports no data instead of failing.
    """

    async def record(self, event: AuditEvent) -> None:
        """Persist one audit event."""
        ...


__all__ = ["AuditLog"]
