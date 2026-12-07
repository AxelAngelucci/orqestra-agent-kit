"""The M7 trace, end to end, with scripted decisions and memory doubles.

Trace (guion.md M7): a camioneta query is qualified, the stock is checked, test-drive
slots are offered, one is reserved, the CRM is updated and the conversation ends with
a handoff to a human. Everything runs with the business content and the permission
policy shipped in ``config/``.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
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
from tests.unit.agent.support import ScriptedDecider, inbound, ref

from agent_kit.agent.service import AgentService, build_agent_service
from agent_kit.config import Settings
from agent_kit.domain import (
    AuditEventType,
    Channel,
    ConversationRef,
    Decision,
    InboundMessage,
    InboxStatus,
    ToolStatus,
)
from agent_kit.ports import Ports
from agent_kit.subagents.qualifier import Qualifier

CUSTOMER = "+5491155500000"
REF = ConversationRef(channel=Channel.WHATSAPP, channel_account_id="acct-1", customer_id=CUSTOMER)
SLOT_START = datetime(2026, 1, 22, 9, 0, tzinfo=UTC)
SLOT_END = datetime(2026, 1, 22, 12, 0, tzinfo=UTC)


class Trace:
    """A small harness that counts turns and drives one conversation."""

    def __init__(self) -> None:
        self.crm = MemoryCRM()
        self.erp = MemoryERP(stock_levels={"camioneta": 2})
        self.calendar = MemoryCalendar()
        self.inbox = MemoryInbox()
        self.audit = MemoryAuditLog()
        self.notifier = MemoryNotifier()
        self.scheduler = MemoryScheduler()
        self.store = MemoryConversationStore()
        self.decider = ScriptedDecider()
        self.ports = Ports(
            crm=self.crm,
            erp=self.erp,
            calendar=self.calendar,
            knowledge=MemoryKnowledgeBase(),
            store=self.store,
            queue=MemoryQueue(),
            audit=self.audit,
            approvals=MemoryApprovalStore(),
            scheduler=self.scheduler,
            notifier=self.notifier,
            inbox=self.inbox,
        )
        self.service: AgentService = build_agent_service(
            Settings(business_config_dir="config"),
            self.ports,
            decider=self.decider,
            qualifier=Qualifier(),
            # The shipped NEGOCIO.md example answers only outside business hours
            # (America/Argentina/Buenos_Aires); pin the clock to a Tuesday 23:00 ART
            # so the trace never depends on the wall clock.
            clock=lambda: datetime(2026, 1, 20, 2, 0, tzinfo=UTC),
        )

    async def say(
        self,
        text: str,
        decision: Decision,
        reply: str,
        *,
        message_id: str,
    ) -> InboundMessage:
        self.decider.decisions.append(decision)
        self.decider.replies.append(reply)
        message = InboundMessage(
            id=message_id,
            conversation=REF,
            sender_id=CUSTOMER,
            text=text,
            received_at=datetime(2026, 1, 20, 12, 0, tzinfo=UTC),
        )
        self.result = await self.service.handle_batch(REF, [message])
        return message


async def test_camioneta_trace_from_query_to_handoff() -> None:
    trace = Trace()

    # Turn 1: the qualification runs, then the stock is checked in the ERP.
    await trace.say(
        "Hola, busco una camioneta usada para trabajar. Tengo un presupuesto de 25000 y "
        "quiero un test drive esta semana.",
        Decision(
            action="use_tool",
            reasoning="check stock",
            tool="erp_stock",
            tool_args={"product": "camioneta"},
        ),
        "Tenemos 2 camionetas disponibles. ¿Querés que te muestre horarios?",
        message_id="msg-1",
    )

    first = trace.result
    assert first.reply is not None
    assert "2 camionetas" in first.reply.text
    assert first.status is InboxStatus.PENDING

    context = trace.decider.contexts[0]
    assert context.qualification is not None
    assert context.qualification.temperature.value == "hot"
    assert context.business.name == "Concesionaria del Sur"
    assert [skill.name for skill in context.skills][:1] == ["qualify-lead"]

    stock_events = [event for event in first.events if event.type is AuditEventType.TOOL_CALL]
    assert stock_events[0].data["tool"] == "erp_stock"
    assert stock_events[0].data["status"] == ToolStatus.OK.value

    # Turn 2: free test-drive slots.
    await trace.say(
        "¿Qué horarios tienen para el test drive?",
        Decision(
            action="use_tool",
            reasoning="offer slots",
            tool="calendar_free_slots",
            tool_args={
                "service": "test-drive",
                "start": SLOT_START.isoformat(),
                "end": SLOT_END.isoformat(),
            },
        ),
        "Tenemos turnos el jueves a las 9 y a las 10.",
        message_id="msg-2",
    )

    slots_events = [
        event for event in trace.result.events if event.type is AuditEventType.TOOL_CALL
    ]
    assert slots_events[0].data["result"]["slots"]

    # Turn 3: reserve the slot.
    await trace.say(
        "Dale, reservá el de las 9.",
        Decision(
            action="use_tool",
            reasoning="reserve",
            tool="calendar_reserve",
            tool_args={
                "service": "test-drive",
                "start": SLOT_START.isoformat(),
                "end": (SLOT_START + timedelta(hours=1)).isoformat(),
                "contact_name": "Ana",
                "contact_phone": CUSTOMER,
            },
        ),
        "Listo, quedó reservado el jueves a las 9.",
        message_id="msg-3",
    )

    assert trace.result.reply is not None
    assert len(trace.calendar.bookings) == 1

    # Turn 4: create the CRM contact.
    await trace.say(
        "¿Me guardás los datos?",
        Decision(
            action="use_tool",
            reasoning="store the contact",
            tool="crm_upsert_contact",
            tool_args={"name": "Ana", "phone": CUSTOMER, "stage": "appointment"},
        ),
        "Listo, ya tengo tus datos.",
        message_id="msg-4",
    )

    contacts = list(trace.crm.contacts.values())
    assert [contact.name for contact in contacts] == ["Ana"]

    # Turn 5: move the CRM stage.
    await trace.say(
        "Dejá el seguimiento anotado.",
        Decision(
            action="use_tool",
            reasoning="move the stage",
            tool="crm_set_stage",
            tool_args={"contact_id": contacts[0].id or "", "stage": "appointment"},
        ),
        "Anotado, cualquier cosa te aviso.",
        message_id="msg-5",
    )

    assert trace.crm.contacts[contacts[0].id or ""].stage == "appointment"

    # Turn 6: the customer asks for a human.
    await trace.say(
        "Quiero hablar con una persona para cerrar la compra.",
        Decision(action="handoff", reasoning="asked for a human", delegate="sales"),
        "Te paso con una persona del equipo.",
        message_id="msg-6",
    )

    final = trace.result
    assert final.handoff is not None
    assert final.status is InboxStatus.OPEN
    assert trace.inbox.statuses[REF.key] is InboxStatus.OPEN
    assert trace.inbox.labels[REF.key][0] == "handoff"
    assert trace.inbox.notifications
    assert trace.notifier.notifications
    assert trace.crm.notes[contacts[0].id or ""]
    assert final.reply is not None
    assert final.reply.text in trace.service.business.handoff_phrases

    # The transcript keeps every inbound and outbound message in order.
    history = trace.store.conversations[REF.key].history
    assert len(history) == 12
    assert [type(message).__name__ for message in history[:2]] == [
        "InboundMessage",
        "OutboundMessage",
    ]

    # Every turn was audited: messages, decisions, tool calls and latencies.
    recorded = {event.type for event in trace.audit.events}
    assert {
        AuditEventType.MESSAGE,
        AuditEventType.DECISION,
        AuditEventType.TOOL_CALL,
        AuditEventType.LATENCY,
        AuditEventType.HANDOFF,
    } <= recorded
    assert not [event for event in trace.audit.events if event.type is AuditEventType.ERROR]
    assert len(trace.erp.quotes) == 0


@pytest.mark.parametrize("customer", ["+5491155500000"])
async def test_trace_uses_one_thread_per_conversation(customer: str) -> None:
    trace = Trace()

    await trace.say(
        "hola",
        Decision(action="respond", reasoning="greet", reply="Hola, ¿qué buscás?"),
        "no se usa",
        message_id="msg-x",
    )

    config = {"configurable": {"thread_id": REF.key}}
    snapshot = await trace.service.graph.aget_state(config)

    assert snapshot.values["conversation"].customer_id == customer
    # The seed state is not shared between conversations.
    other = await trace.service.graph.aget_state({"configurable": {"thread_id": "other"}})
    assert other.values == {}


def test_inbound_helper_and_ref_agree() -> None:
    assert inbound("hola").conversation.key == ref().key
