"""Ops: too many errors inside a window become one alert to the team.

The worker records the moment of every failed batch or job. When the number of errors
inside ``error_rate_window_minutes`` (10 by default) exceeds ``error_rate_threshold``
(5 by default) the rule fires once: the notifier tells ``alert_recipient`` and the audit
log gets a ``critical`` guardrail event. The counters are kept in the worker process;
the audit log stays the durable trail.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta

from agent_kit.domain.audit import AuditEvent, AuditEventType
from agent_kit.domain.messages import ConversationRef
from agent_kit.guardrails.base import guardrail_event, handoff
from agent_kit.guardrails.loader import (
    DEFAULT_ERROR_RATE_THRESHOLD,
    DEFAULT_ERROR_RATE_WINDOW_MINUTES,
)

#: Name of the rule, also the ``guardrail`` key of its audit event.
ERROR_ALERT = "error_alert"

#: Reason recorded when the error rate exceeded the threshold.
ERROR_RATE = "error_rate"

#: The text the team receives.
ERROR_ALERT_TEXT = (
    "se superó la tasa de errores configurada: {count} errores en los últimos "
    "{window} minutos. Revisá la auditoría del worker."
)


class ErrorAlert:
    """The error-rate alert: a window, a threshold and one notification."""

    name = ERROR_ALERT

    def __init__(
        self,
        *,
        window_minutes: int = DEFAULT_ERROR_RATE_WINDOW_MINUTES,
        threshold: int = DEFAULT_ERROR_RATE_THRESHOLD,
    ) -> None:
        self.window_minutes = window_minutes
        self.threshold = threshold

    def in_window(self, moments: Sequence[datetime], now: datetime) -> list[datetime]:
        """The moments that fall inside the window that ends at ``now``."""
        cutoff = now - timedelta(minutes=self.window_minutes)
        return [moment for moment in moments if moment >= cutoff]

    def should_alert(self, count: int) -> bool:
        """Whether ``count`` errors already exceed the threshold."""
        return count > self.threshold

    def message(self, count: int) -> str:
        """The one-line alert the notifier sends."""
        return ERROR_ALERT_TEXT.format(count=count, window=self.window_minutes)


def error_alert_event(
    conversation: ConversationRef,
    *,
    count: int,
    window_minutes: int = DEFAULT_ERROR_RATE_WINDOW_MINUTES,
    threshold: int = DEFAULT_ERROR_RATE_THRESHOLD,
) -> AuditEvent:
    """Build the ``critical`` audit event of one error-rate alert."""
    event = guardrail_event(
        conversation,
        handoff(ERROR_ALERT, ERROR_RATE, severity="critical"),
    )
    data = dict(event.data)
    data.update(
        {
            "count": count,
            "window_minutes": window_minutes,
            "threshold": threshold,
        }
    )
    return AuditEvent(
        id=event.id,
        conversation=conversation,
        type=AuditEventType.GUARDRAIL,
        data=data,
    )


__all__ = [
    "ERROR_ALERT",
    "ERROR_ALERT_TEXT",
    "ERROR_RATE",
    "ErrorAlert",
    "error_alert_event",
]
