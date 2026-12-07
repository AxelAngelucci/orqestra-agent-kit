"""Ops: a batch that keeps failing becomes a dead letter instead of looping forever.

The worker retries a failed batch; after ``max_requeue_attempts`` (3 by default) it
moves the in-flight messages to the queue's dead-letter list, audits a ``critical``
guardrail event and leaves a private note for the team. The rule is here so the count
and the wording live next to the other ops rules.
"""

from __future__ import annotations

from agent_kit.domain.audit import AuditEvent, AuditEventType
from agent_kit.domain.messages import ConversationRef
from agent_kit.guardrails.base import block, guardrail_event
from agent_kit.guardrails.loader import DEFAULT_MAX_REQUEUE_ATTEMPTS

#: Name of the rule, also the ``guardrail`` key of its audit event.
DEAD_LETTER = "dead_letter"

#: Reason recorded when the attempts ran out.
MAX_REQUEUE_REACHED = "max_requeue_attempts"

#: The private note the team reads when a batch lands in the dead-letter list.
DEAD_LETTER_NOTE = (
    "el lote no se pudo procesar después de los intentos configurados "
    "y quedó en la lista de mensajes muertos"
)


class DeadLetter:
    """The retry budget of one batch."""

    name = DEAD_LETTER

    def __init__(self, max_requeue_attempts: int = DEFAULT_MAX_REQUEUE_ATTEMPTS) -> None:
        self.max_requeue_attempts = max_requeue_attempts

    def should_move(self, attempts: int) -> bool:
        """Whether ``attempts`` failures already spent the retry budget."""
        return attempts >= self.max_requeue_attempts

    def note(self) -> str:
        """The private note for the team."""
        return DEAD_LETTER_NOTE


def dead_letter_event(
    conversation: ConversationRef,
    *,
    attempts: int,
    error: str = "",
) -> AuditEvent:
    """Build the ``critical`` audit event of a dead letter (plus its error detail)."""
    event = guardrail_event(
        conversation,
        block(DEAD_LETTER, MAX_REQUEUE_REACHED, severity="critical"),
    )
    data = dict(event.data)
    data["attempts"] = attempts
    if error:
        data["error"] = error
    return AuditEvent(
        id=event.id,
        conversation=conversation,
        type=AuditEventType.GUARDRAIL,
        data=data,
    )


__all__ = [
    "DEAD_LETTER",
    "DEAD_LETTER_NOTE",
    "MAX_REQUEUE_REACHED",
    "DeadLetter",
    "dead_letter_event",
]
