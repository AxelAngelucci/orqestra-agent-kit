"""Ops: the worker heartbeat the gateway reports on ``GET /health``.

The worker and the gateway run in separate processes in the compose deployment, so
this object is the in-process view: the worker updates it on every tick, error and dead
letter, and the gateway reads it. The audit log remains the durable record a person
reads; the heartbeat is the cheap liveness signal a load balancer probes.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any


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


#: The process-wide heartbeat, so the worker and the gateway share one object.
_DEFAULT = WorkerHealth()


def worker_health() -> WorkerHealth:
    """Return the process-wide heartbeat object."""
    return _DEFAULT


__all__ = ["WorkerHealth", "worker_health"]
