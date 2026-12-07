"""Ops guardrails: the rules of the operator surfaces and the worker's duties.

They are not part of the four message stages: :class:`AdminAuthorization` guards the
``/admin/*`` routes, :class:`DeadLetter` bounds the retries of a batch,
:class:`ErrorAlert` watches the error rate and :class:`WorkerHealth` is the heartbeat
``/health`` reports.
"""

from __future__ import annotations

from agent_kit.guardrails.ops.admin_auth import (
    ADMIN_AUTH,
    ADMIN_DISABLED,
    ADMIN_TOKEN_INVALID,
    AdminAuthorization,
)
from agent_kit.guardrails.ops.dead_letter import (
    DEAD_LETTER,
    DEAD_LETTER_NOTE,
    MAX_REQUEUE_REACHED,
    DeadLetter,
    dead_letter_event,
)
from agent_kit.guardrails.ops.error_alert import (
    ERROR_ALERT,
    ERROR_RATE,
    ErrorAlert,
    error_alert_event,
)
from agent_kit.guardrails.ops.health import (
    DEFAULT_HEARTBEAT_SECONDS,
    WorkerHealth,
    heartbeat_event,
    heartbeat_from_events,
    heartbeat_is_fresh,
    worker_health,
)

__all__ = [
    "ADMIN_AUTH",
    "ADMIN_DISABLED",
    "ADMIN_TOKEN_INVALID",
    "DEAD_LETTER",
    "DEAD_LETTER_NOTE",
    "DEFAULT_HEARTBEAT_SECONDS",
    "ERROR_ALERT",
    "ERROR_RATE",
    "MAX_REQUEUE_REACHED",
    "AdminAuthorization",
    "DeadLetter",
    "ErrorAlert",
    "WorkerHealth",
    "dead_letter_event",
    "error_alert_event",
    "heartbeat_event",
    "heartbeat_from_events",
    "heartbeat_is_fresh",
    "worker_health",
]
