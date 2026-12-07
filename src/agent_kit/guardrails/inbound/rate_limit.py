"""Inbound: how many replies has this customer already received today?

Two caps, both counted from what the agent really sent (``message`` audit events whose
``direction`` is ``out``, or the stored transcript when the audit sink cannot be read):

* ``max_replies_per_customer_per_day`` (default 30) — every conversation of the same
  customer on the same day adds up, so a burst of new threads cannot bypass it;
* ``max_replies_per_conversation`` (default 200) — a single endless thread stops too.

Reaching a cap is a ``handoff``: a person takes over, receives a private note, and the
customer gets the natural handoff phrase. The team is not paged twice: the point of the
limit is that the agent goes quiet before it becomes a spam loop.
"""

from __future__ import annotations

import inspect
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from agent_kit.domain.audit import AuditEvent, AuditEventType
from agent_kit.domain.conversation import Conversation, Message
from agent_kit.domain.messages import ConversationRef, OutboundMessage
from agent_kit.guardrails.base import GuardrailDecision, handoff, permit
from agent_kit.guardrails.context import GuardrailContext
from agent_kit.ports.audit import AuditLog
from agent_kit.ports.store import ConversationStore

#: Name of the guardrail, also the ``guardrail`` key of its audit events.
RATE_LIMIT = "rate_limit"

#: Reason recorded when a cap is reached.
RATE_LIMIT_REACHED = "rate_limit"


class RateLimit:
    """Inbound: stop answering a customer who already received too many replies."""

    name = RATE_LIMIT

    def __init__(
        self,
        *,
        store: ConversationStore,
        audit: AuditLog | None = None,
        max_replies_per_customer_per_day: int = 30,
        max_replies_per_conversation: int = 200,
    ) -> None:
        self._store = store
        self._audit = audit
        self._max_per_customer_per_day = max_replies_per_customer_per_day
        self._max_per_conversation = max_replies_per_conversation

    async def evaluate(self, context: GuardrailContext) -> GuardrailDecision:
        """Hand the conversation over when either cap is already reached."""
        conversations = await self._customer_conversations(context)
        for conversation in conversations:
            if conversation.ref.key != context.conversation.key:
                continue
            sent_here = _outbound_count(conversation.history)
            if sent_here >= self._max_per_conversation:
                return handoff(self.name, RATE_LIMIT_REACHED, severity="warning")
        sent_today = 0
        for conversation in conversations:
            sent_today += await self._replies_today(conversation, context)
        if sent_today >= self._max_per_customer_per_day:
            return handoff(self.name, RATE_LIMIT_REACHED, severity="warning")
        return permit(self.name, reason="under_limit")

    # --- counting ---------------------------------------------------------

    async def _replies_today(self, conversation: Conversation, context: GuardrailContext) -> int:
        """Replies sent to ``conversation`` since the start of ``context.now``'s day."""
        events = await self._outbound_events(conversation.ref)
        if events is None:
            # No readable audit sink: count the transcript (it carries no timestamps,
            # so the whole conversation stands in for the day).
            return _outbound_count(conversation.history)
        start = _start_of_day(context.now)
        return sum(1 for event in events if event.at >= start)

    async def _outbound_events(self, ref: ConversationRef) -> list[AuditEvent] | None:
        """The ``message`` audit events of one conversation, or ``None`` when unreadable."""
        reader: Any = getattr(self._audit, "for_conversation", None)
        if not callable(reader):
            return None
        result: Any = reader(ref, event_type=AuditEventType.MESSAGE)
        if inspect.isawaitable(result):
            result = await result
        return [
            event
            for event in result
            if isinstance(event, AuditEvent) and event.data.get("direction") == "out"
        ]

    async def _customer_conversations(self, context: GuardrailContext) -> list[Conversation]:
        """Every stored conversation of the same customer (the current one included)."""
        customer = context.conversation.customer_id
        stored = await self._store.list_conversations()
        return [conversation for conversation in stored if conversation.ref.customer_id == customer]


def _outbound_count(history: Sequence[Message]) -> int:
    """How many replies a transcript holds."""
    return sum(1 for message in history if isinstance(message, OutboundMessage))


def _start_of_day(moment: datetime) -> datetime:
    """Midnight (UTC) of ``moment``'s day, the window a daily cap counts."""
    return moment.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)


__all__ = ["RATE_LIMIT", "RATE_LIMIT_REACHED", "RateLimit"]
