"""Ops: the worker heartbeat the gateway reports on ``GET /health``.

The worker and the gateway run in separate processes in the compose deployment. The
heartbeat therefore exists twice:

* **in process** — :class:`WorkerHealth`, updated by the worker on every tick, error and
  dead letter and read by a gateway that shares the process (tests, a single container);
* **in the audit log** — the same snapshot persisted as a ``guardrail`` event (with
  ``guardrail: "worker_health"``) every ``heartbeat_seconds`` and immediately on an error
  or a dead letter. ``GET /health`` reads the last one when the in-process heartbeat is
  absent or stale, so a load balancer probing the API process still sees the worker that
  lives next door.

The beat is deliberately cheap: one small event every ``HEARTBEAT_STALE_AFTER`` seconds
at most, never one per message.
"""

from __future__ import annotations

import inspect
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from agent_kit.domain.audit import AuditEvent, AuditEventType
from agent_kit.domain.channel import Channel
from agent_kit.domain.messages import ConversationRef
from agent_kit.guardrails.base import PERMIT

#: Name of the rule, also the ``guardrail`` key of its audit events.
WORKER_HEALTH = "worker_health"

#: Reasons carried by a persisted snapshot.
HEARTBEAT_TICK = "tick"
HEARTBEAT_ERROR = "error"
HEARTBEAT_DEAD_LETTER = "dead_letter"

#: How old the last in-process tick may be before ``/health`` looks in the audit log.
HEARTBEAT_STALE_AFTER = timedelta(minutes=2)

#: How far back ``/health`` searches for the last persisted snapshot.
HEARTBEAT_LOOKBACK = timedelta(hours=1)

#: Account id of the synthetic conversation a heartbeat event belongs to.
HEARTBEAT_ACCOUNT_ID = "worker"

#: Default seconds between two persisted snapshots (a worker tick is ~1 s).
DEFAULT_HEARTBEAT_SECONDS = 30.0


@dataclass(slots=True)
class WorkerHealth:
    """The last signals of the worker process."""

    last_tick_at: datetime | None = None
    last_error_at: datetime | None = None
    dead_letters: int = 0

    def record_tick(self, now: datetime) -> None:
        """Remember that one full worker tick finished at ``now``."""
        self.last_tick_at = now

    def record_error(self, now: datetime) -> None:
        """Remember the moment of the last failed batch or job."""
        self.last_error_at = now

    def record_dead_letter(self, count: int = 1) -> None:
        """Add ``count`` batches to the dead-letter counter."""
        self.dead_letters += count

    def snapshot(self) -> dict[str, Any]:
        """The JSON-friendly shape of the heartbeat, as ``/health`` reports it."""
        return {
            "last_tick_at": self.last_tick_at.isoformat() if self.last_tick_at else None,
            "last_error_at": self.last_error_at.isoformat() if self.last_error_at else None,
            "dead_letters": self.dead_letters,
        }

    @classmethod
    def from_snapshot(cls, snapshot: Mapping[str, Any]) -> WorkerHealth:
        """Rebuild the heartbeat from a persisted snapshot (``None`` means unset)."""
        return cls(
            last_tick_at=_moment(snapshot.get("last_tick_at")),
            last_error_at=_moment(snapshot.get("last_error_at")),
            dead_letters=_count(snapshot.get("dead_letters")),
        )


#: The process-wide heartbeat, so the worker and the gateway share one object.
_DEFAULT = WorkerHealth()


def worker_health() -> WorkerHealth:
    """Return the process-wide heartbeat object."""
    return _DEFAULT


def worker_conversation() -> ConversationRef:
    """The out-of-band conversation a heartbeat is recorded under."""
    return ConversationRef(
        channel=Channel.SMS,
        channel_account_id=HEARTBEAT_ACCOUNT_ID,
        customer_id=HEARTBEAT_ACCOUNT_ID,
    )


def heartbeat_event(
    health: WorkerHealth,
    *,
    at: datetime | None = None,
    reason: str = HEARTBEAT_TICK,
) -> AuditEvent:
    """Build the ``guardrail`` event that persists one heartbeat snapshot.

    The payload keeps the four documented guardrail keys and adds the snapshot, so a
    reader sees both the rule (``worker_health``) and the data.
    """
    return AuditEvent(
        id=uuid4().hex,
        conversation=worker_conversation(),
        type=AuditEventType.GUARDRAIL,
        data={
            "guardrail": WORKER_HEALTH,
            "action": PERMIT,
            "reason": reason,
            "severity": "info",
            **health.snapshot(),
        },
        at=at or datetime.now(UTC),
    )


def heartbeat_is_fresh(
    health: WorkerHealth,
    *,
    now: datetime,
    max_age: timedelta = HEARTBEAT_STALE_AFTER,
) -> bool:
    """Whether this heartbeat was updated recently enough to be trusted as liveness."""
    if health.last_tick_at is None:
        return False
    return now - health.last_tick_at <= max_age


async def latest_heartbeat(
    audit: object,
    *,
    now: datetime,
    lookback: timedelta = HEARTBEAT_LOOKBACK,
) -> WorkerHealth | None:
    """Read the last persisted heartbeat from ``audit``, or ``None`` when there is none.

    Uses the optional ``read_since`` capability of the audit sink, falling back to a
    plain ``events`` list (the in-test double). A sink that cannot be read, or a window
    with no heartbeat, answers ``None`` and ``/health`` keeps the in-process view.
    """
    moment = now - lookback
    events = await _read_since(audit, moment)
    if events is None:
        return None
    return heartbeat_from_events(events)


async def _read_since(audit: object, moment: datetime) -> list[AuditEvent] | None:
    """The guardrail events since ``moment``, or ``None`` when the sink cannot be read."""
    reader = getattr(audit, "read_since", None)
    if callable(reader):
        events: Any = reader(moment, event_type=AuditEventType.GUARDRAIL)
        if inspect.isawaitable(events):
            events = await events
        return list(events)
    events = getattr(audit, "events", None)
    if isinstance(events, list):
        return [
            event
            for event in events
            if event.at >= moment and event.type is AuditEventType.GUARDRAIL
        ]
    return None


def heartbeat_from_events(events: list[AuditEvent]) -> WorkerHealth | None:
    """Return the snapshot of the last ``worker_health`` event, if the batch has one."""
    for event in reversed(events):
        if event.type is AuditEventType.GUARDRAIL and event.data.get("guardrail") == WORKER_HEALTH:
            return WorkerHealth.from_snapshot(event.data)
    return None


def _moment(value: object) -> datetime | None:
    """Parse an ISO timestamp from a snapshot (``None`` when it is absent or unset)."""
    if isinstance(value, datetime):
        return value
    if isinstance(value, str) and value:
        try:
            return datetime.fromisoformat(value)
        except ValueError:
            return None
    return None


def _count(value: object) -> int:
    """Parse the dead-letter counter of a snapshot."""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return 0


__all__ = [
    "DEFAULT_HEARTBEAT_SECONDS",
    "HEARTBEAT_ACCOUNT_ID",
    "HEARTBEAT_DEAD_LETTER",
    "HEARTBEAT_ERROR",
    "HEARTBEAT_LOOKBACK",
    "HEARTBEAT_STALE_AFTER",
    "HEARTBEAT_TICK",
    "WORKER_HEALTH",
    "WorkerHealth",
    "heartbeat_event",
    "heartbeat_from_events",
    "heartbeat_is_fresh",
    "latest_heartbeat",
    "worker_conversation",
    "worker_health",
]
