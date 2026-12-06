"""Prove the conformance suite runs, using the in-test memory doubles.

Adapter tests (T5/T6) reuse ``tests.contract.suite`` the same way.
"""

from __future__ import annotations

from datetime import UTC, datetime

from tests.contract import suite as conformance
from tests.contract.support import (
    MemoryApprovalStore,
    MemoryAuditLog,
    MemoryCalendar,
    MemoryChannelGateway,
    MemoryConversationStore,
    MemoryCRM,
    MemoryERP,
    MemoryInbox,
    MemoryKnowledgeBase,
    MemoryNotifier,
    MemoryQueue,
    MemoryScheduler,
)

from agent_kit.domain import Channel
from agent_kit.ports import (
    CRM,
    ERP,
    ApprovalStore,
    AuditLog,
    Calendar,
    ChannelGateway,
    ConversationStore,
    Inbox,
    KnowledgeBase,
    Notifier,
    Queue,
    Scheduler,
)

NOW = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
INBOUND_PAYLOAD = b'{"id": "msg-1", "customer_id": "cust-1", "sender_id": "cust-1", "text": "hola"}'


def test_memory_doubles_satisfy_the_protocols() -> None:
    assert isinstance(MemoryChannelGateway(), ChannelGateway)
    assert isinstance(MemoryInbox(), Inbox)
    assert isinstance(MemoryCRM(), CRM)
    assert isinstance(MemoryERP(), ERP)
    assert isinstance(MemoryCalendar(), Calendar)
    assert isinstance(MemoryKnowledgeBase(), KnowledgeBase)
    assert isinstance(MemoryConversationStore(), ConversationStore)
    assert isinstance(MemoryQueue(), Queue)
    assert isinstance(MemoryAuditLog(), AuditLog)
    assert isinstance(MemoryApprovalStore(), ApprovalStore)
    assert isinstance(MemoryScheduler(), Scheduler)
    assert isinstance(MemoryNotifier(), Notifier)


async def test_channel_gateway_conformance() -> None:
    gateway = MemoryChannelGateway()

    await conformance.check_channel_gateway(
        gateway,
        inbound_payload=INBOUND_PAYLOAD,
        inbound_headers={"content-type": "application/json"},
        channel=Channel.WHATSAPP,
    )

    assert [text for _, text in gateway.sent] == ["conformance ping"]


async def test_inbox_conformance() -> None:
    inbox = MemoryInbox()

    await conformance.check_inbox(inbox, conformance.make_ref())

    assert inbox.statuses[conformance.make_ref().key] == "pending"


async def test_crm_conformance() -> None:
    await conformance.check_crm(MemoryCRM())


async def test_erp_conformance() -> None:
    await conformance.check_erp(MemoryERP())


async def test_calendar_conformance() -> None:
    await conformance.check_calendar(MemoryCalendar())


async def test_knowledge_base_conformance() -> None:
    await conformance.check_knowledge_base(MemoryKnowledgeBase())


async def test_conversation_store_conformance() -> None:
    await conformance.check_conversation_store(MemoryConversationStore(), conformance.make_ref())


async def test_queue_conformance() -> None:
    await conformance.check_queue(
        MemoryQueue(),
        [
            conformance.make_ref(customer_id="cust-queue-1"),
            conformance.make_ref(customer_id="cust-queue-2"),
        ],
    )


async def test_audit_log_conformance() -> None:
    await conformance.check_audit_log(MemoryAuditLog(), conformance.make_ref())


async def test_approval_store_conformance() -> None:
    await conformance.check_approval_store(MemoryApprovalStore(), conformance.make_ref())


async def test_scheduler_conformance() -> None:
    await conformance.check_scheduler(MemoryScheduler(), conformance.make_ref())


async def test_notifier_conformance() -> None:
    await conformance.check_notifier(MemoryNotifier())
