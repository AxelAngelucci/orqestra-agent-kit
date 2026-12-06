"""The recorder that writes audit events and measures node duration.

``AuditRecorder`` is the only object the agent uses to emit audit events. It always
forwards to the ``AuditLog`` port and keeps the events of the current run in a local
buffer so ``AgentService`` can return them in ``HandleResult.events``.

Concurrency: the graph runs one conversation per ``asyncio`` task, so the active
recorder travels in a :class:`contextvars.ContextVar` (``current_recorder``) instead
of being stored on the service.
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from contextvars import ContextVar, Token

from agent_kit.domain.audit import AuditEvent
from agent_kit.domain.messages import ConversationRef
from agent_kit.observability.events import error_event, latency_event
from agent_kit.ports.audit import AuditLog


class NullAuditLog:
    """Audit sink used when no recorder was installed (e.g. a bare graph run)."""

    async def record(self, event: AuditEvent) -> None:
        """Accept and discard the event."""


class AuditRecorder:
    """Writes every event to the ``AuditLog`` port and measures durations."""

    def __init__(self, audit: AuditLog, events: list[AuditEvent] | None = None) -> None:
        self._audit = audit
        self._events: list[AuditEvent] = events if events is not None else []

    @property
    def events(self) -> list[AuditEvent]:
        """Events recorded by this recorder, in order."""
        return self._events

    def child(self) -> AuditRecorder:
        """Return a recorder sharing the audit port but keeping its own buffer."""
        return AuditRecorder(self._audit)

    async def record(self, event: AuditEvent) -> AuditEvent:
        """Persist ``event`` and keep it in the run buffer."""
        self._events.append(event)
        await self._audit.record(event)
        return event

    @asynccontextmanager
    async def measure(self, *, conversation: ConversationRef, node: str) -> AsyncIterator[None]:
        """Measure the node block: audit an error if it raises, then its latency."""
        started = time.perf_counter()
        try:
            yield
        except Exception as exc:
            await self.record(error_event(conversation, str(exc), where=node))
            raise
        finally:
            duration_ms = int((time.perf_counter() - started) * 1000)
            await self.record(latency_event(conversation, node=node, duration_ms=duration_ms))


_current: ContextVar[AuditRecorder | None] = ContextVar("agent_kit_audit_recorder", default=None)
_fallback = AuditRecorder(NullAuditLog())


def peek_recorder() -> AuditRecorder | None:
    """Return the active recorder, or ``None`` when no run installed one."""
    return _current.get()


def current_recorder() -> AuditRecorder:
    """Return the recorder of the running graph invocation."""
    recorder = _current.get()
    return recorder if recorder is not None else _fallback


def use_recorder(recorder: AuditRecorder) -> Token[AuditRecorder | None]:
    """Install ``recorder`` as the active recorder for the current context."""
    return _current.set(recorder)


def reset_recorder(token: Token[AuditRecorder | None]) -> None:
    """Restore the recorder that was active before ``use_recorder``."""
    _current.reset(token)


__all__ = [
    "AuditRecorder",
    "NullAuditLog",
    "current_recorder",
    "peek_recorder",
    "reset_recorder",
    "use_recorder",
]
