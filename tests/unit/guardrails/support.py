"""Shared helpers for the guardrail unit tests: contexts, exact dates, one business."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

from tests.unit.agent.support import BUSINESS, NOW, inbound, ref

from agent_kit.config import Settings
from agent_kit.domain import BusinessProfile, InboxStatus
from agent_kit.domain.conversation import Message
from agent_kit.domain.messages import ConversationRef, InboundMessage
from agent_kit.guardrails.context import GuardrailContext

#: Weekday opening hours of the "team on duty" business below.
HOURS = {
    "lunes a viernes": "09:00 a 18:00",
    "sábados": "09:00-13:00",
    "domingos": "cerrado",
}

#: A Thursday at noon: the team is on duty.
TEAM_HOURS = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)

#: A Thursday at night: the agent is the one answering.
AGENT_HOURS = datetime(2026, 1, 15, 21, 30, tzinfo=UTC)


def scheduled_business(
    *,
    availability: str = "outside_business_hours",
    behavior: str = "handoff",
) -> BusinessProfile:
    """A business that schedules the agent, built from markdown like NEGOCIO.md."""
    lines = [
        "---",
        "name: Concesionaria Demo",
        f"agent_availability: {availability}",
        f"team_hours_behavior: {behavior}",
        'away_message: "Ahora te atiende una persona del equipo."',
        'handoff_message: "Te paso con una persona del equipo."',
        'fallback_reply: "¿Te cuento otra opción?"',
        "timezone: UTC",
        "hours:",
    ]
    lines.extend(f'  "{day}": "{value}"' for day, value in HOURS.items())
    lines.extend(["---", "", "Somos una concesionaria de autos usados.", ""])
    return BusinessProfile.from_markdown("\n".join(lines))


def context(
    *,
    text: str | None = "hola",
    reply: str | None = None,
    messages: Sequence[InboundMessage] = (),
    history: Sequence[Message] = (),
    status: InboxStatus = InboxStatus.PENDING,
    business: BusinessProfile | None = BUSINESS,
    settings: Settings | None = None,
    now: datetime = NOW,
    customer_id: str = "+5491100000000",
    **extra: object,
) -> GuardrailContext:
    """Build a guardrail context, with the inbound batch from ``text`` when given."""
    conversation: ConversationRef = ref(customer_id)
    batch = list(messages)
    if text is not None:
        batch = [
            InboundMessage(
                id="msg-1",
                conversation=conversation,
                sender_id=customer_id,
                text=text,
                received_at=now,
            )
        ]
    return GuardrailContext(
        conversation=conversation,
        now=now,
        messages=batch,
        history=history,
        business=business,
        settings=settings,
        status=status,
        reply=reply,
        **extra,  # type: ignore[arg-type]
    )


__all__ = [
    "AGENT_HOURS",
    "BUSINESS",
    "HOURS",
    "NOW",
    "TEAM_HOURS",
    "context",
    "inbound",
    "ref",
    "scheduled_business",
]
