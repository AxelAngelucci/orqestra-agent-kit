"""AuditLog port: append-only record of everything the agent does."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from agent_kit.domain.audit import AuditEvent


@runtime_checkable
class AuditLog(Protocol):
    """Sink for audit events (logs, Postgres, LangSmith-less tracing...)."""

    async def record(self, event: AuditEvent) -> None:
        """Persist one audit event."""
        ...


__all__ = ["AuditLog"]
