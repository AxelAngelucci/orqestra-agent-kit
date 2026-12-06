"""Shared helpers for the agent unit tests: fake ports, scripted deciders, service."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.runnables import RunnableLambda
from tests.contract.support import (
    MemoryApprovalStore,
    MemoryAuditLog,
    MemoryCalendar,
    MemoryConversationStore,
    MemoryCRM,
    MemoryERP,
    MemoryInbox,
    MemoryKnowledgeBase,
    MemoryNotifier,
    MemoryQueue,
    MemoryScheduler,
)

from agent_kit.domain import (
    BusinessProfile,
    Channel,
    Contact,
    ConversationRef,
    Decision,
    InboundMessage,
    JobKind,
    LeadCriteria,
    LeadQualification,
    ScheduledJob,
    Snippet,
)
from agent_kit.ports import Ports

NOW = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
BUSINESS = BusinessProfile.from_markdown(
    """---
name: Concesionaria Demo
hours:
  weekdays: "09:00-18:00"
services:
  - venta de autos
  - test drive
policies:
  - anticipo del 20%
tone: "cercano y profesional"
what_it_may_promise:
  - disponibilidad de stock
what_it_escalates:
  - descuentos fuera de lista
handoff_message: "Te paso con una persona del equipo."
fallback_reply: "¿Te cuento otra opción?"
handoff_recipient: "ventas@example.com"
---

Somos una concesionaria de autos usados.
"""
)


def make_ports(
    *,
    crm: MemoryCRM | None = None,
    erp: MemoryERP | None = None,
    calendar: MemoryCalendar | None = None,
    knowledge: MemoryKnowledgeBase | None = None,
    store: MemoryConversationStore | None = None,
    audit: MemoryAuditLog | None = None,
    approvals: MemoryApprovalStore | None = None,
    scheduler: MemoryScheduler | None = None,
    notifier: MemoryNotifier | None = None,
    inbox: MemoryInbox | None = None,
) -> Ports:
    """Ports wired with the in-test memory doubles (same doubles as the contract suite)."""
    return Ports(
        crm=crm or MemoryCRM(),
        erp=erp
        or MemoryERP(
            stock_levels={"camioneta": 2, "sedan": 3},
            prices={"camioneta": Decimal("25000.00"), "sedan": Decimal("15000.00")},
        ),
        calendar=calendar or MemoryCalendar(),
        knowledge=knowledge
        or MemoryKnowledgeBase(
            snippets=[Snippet(id="kb-1", text="La garantia es de 3 anos.", source="manual")]
        ),
        store=store or MemoryConversationStore(),
        queue=MemoryQueue(),
        audit=audit or MemoryAuditLog(),
        approvals=approvals or MemoryApprovalStore(),
        scheduler=scheduler or MemoryScheduler(),
        notifier=notifier or MemoryNotifier(),
        channels={},
        inbox=inbox,
    )


def ref(customer_id: str = "+5491100000000") -> ConversationRef:
    return ConversationRef(
        channel=Channel.WHATSAPP, channel_account_id="acct-1", customer_id=customer_id
    )


def inbound(text: str, *, message_id: str = "msg-1", at: datetime | None = None) -> InboundMessage:
    return InboundMessage(
        id=message_id,
        conversation=ref(),
        sender_id="+5491100000000",
        text=text,
        received_at=at or NOW,
    )


def qualification(score: int = 55, stage: str = "qualifying") -> LeadQualification:
    return LeadQualification.from_score(
        intention="comprar una camioneta",
        criteria=LeadCriteria(need="camioneta usada", urgency="este mes"),
        score=score,
        suggested_stage=stage,
    )


@dataclass
class ScriptedDecider:
    """A ``Decider`` that returns the scripted decisions in order.

    It also implements the optional ``ReplyComposer`` protocol, so the ``responder``
    node can produce a deterministic reply after a tool call.
    """

    decisions: list[Decision] = field(default_factory=list)
    replies: list[str] = field(default_factory=list)
    calls: list[dict[str, Any]] = field(default_factory=list)
    contexts: list[Any] = field(default_factory=list)
    default_reply: str = "Listo, cualquier cosa me avisas."
    calls_before_exhausted: int = 0

    async def decide(self, state: dict[str, Any], context: Any) -> Decision:
        self.calls.append(dict(state))
        self.contexts.append(context)
        self.calls_before_exhausted += 1
        if self.decisions:
            return self.decisions.pop(0)
        return Decision(action="respond", reasoning="nothing left to do", reply=self.default_reply)

    async def compose(self, state: dict[str, Any], context: Any) -> str:
        self.calls.append(dict(state))
        self.contexts.append(context)
        if self.replies:
            return self.replies.pop(0)
        return self.default_reply


@dataclass
class StaticQualifications:
    """A ``Qualifier`` double returning a fixed qualification."""

    value: LeadQualification = field(default_factory=qualification)
    calls: list[tuple[str, BusinessProfile]] = field(default_factory=list)

    async def qualify(self, transcript: str, business: BusinessProfile) -> LeadQualification:
        self.calls.append((transcript, business))
        return self.value


def contact(contact_id: str = "contact-1", name: str = "Ana") -> Contact:
    return Contact(name=name, id=contact_id, phone="+5491100000000", stage="new")


def follow_up_job(
    *,
    job_id: str = "job-1",
    due: datetime | None = None,
    payload: dict[str, Any] | None = None,
    kind: str = "follow_up",
) -> ScheduledJob:
    return ScheduledJob(
        id=job_id,
        conversation=ref(),
        kind=JobKind(kind),
        due=due or NOW - timedelta(hours=1),
        payload=payload if payload is not None else {},
    )


class StructuredFakeChatModel(FakeMessagesListChatModel):
    """A fake chat model whose ``with_structured_output`` returns a fixed payload."""

    payload: Any = None
    failure: Exception | None = None

    def with_structured_output(self, schema: Any, **kwargs: Any) -> Any:
        del schema, kwargs

        def build(_: Any) -> Any:
            if self.failure is not None:
                raise self.failure
            return self.payload

        return RunnableLambda(build)
