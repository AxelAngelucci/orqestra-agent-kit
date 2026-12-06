"""Tests for the in-memory conversation, audit and approval stores."""

from __future__ import annotations

from typing import Literal

import pytest
from tests.contract import suite as conformance

from agent_kit.adapters.store.memory import (
    MemoryApprovalStore,
    MemoryAuditLog,
    MemoryConversationStore,
)
from agent_kit.domain import Approval, ApprovalStatus, AuditEventType, Channel, InboxStatus
from agent_kit.ports import ApprovalStore, AuditLog, ConversationStore


def test_memory_stores_satisfy_their_ports() -> None:
    assert isinstance(MemoryConversationStore(), ConversationStore)
    assert isinstance(MemoryAuditLog(), AuditLog)
    assert isinstance(MemoryApprovalStore(), ApprovalStore)


async def test_memory_conversation_store_conformance() -> None:
    await conformance.check_conversation_store(MemoryConversationStore(), conformance.make_ref())


async def test_memory_conversation_store_keeps_one_transcript_per_conversation() -> None:
    store = MemoryConversationStore()
    whatsapp = conformance.make_ref(customer_id="cust-1")
    email = conformance.make_ref(channel=Channel.EMAIL, customer_id="cust-1")

    await store.append_history(whatsapp, [conformance.make_inbound(whatsapp, "w-1")])
    await store.append_history(email, [conformance.make_inbound(email, "e-1")])

    whatsapp_stored = await store.get(whatsapp)
    email_stored = await store.get(email)
    assert whatsapp_stored is not None and email_stored is not None
    assert [message.id for message in whatsapp_stored.history] == ["w-1"]
    assert [message.id for message in email_stored.history] == ["e-1"]
    assert len(await store.list_conversations()) == 2


async def test_memory_conversation_store_set_status_creates_the_conversation() -> None:
    store = MemoryConversationStore()
    ref = conformance.make_ref()

    await store.set_status(ref, InboxStatus.OPEN)

    created = await store.get(ref)
    assert created is not None
    assert created.status is InboxStatus.OPEN
    assert created.history == ()
    assert created.updated_at is not None


async def test_memory_audit_log_filters_by_conversation_and_type() -> None:
    log = MemoryAuditLog()
    first = conformance.make_ref(customer_id="cust-a")
    second = conformance.make_ref(customer_id="cust-b")

    await conformance.check_audit_log(log, first)
    await conformance.check_audit_log(log, second)

    assert len(log.events) == 2 * len(list(AuditEventType))
    assert len(log.query(event_type=AuditEventType.ERROR)) == 2
    assert len(log.query(conversation=first)) == len(list(AuditEventType))
    assert [
        event.id for event in log.query(conversation=first, event_type=AuditEventType.ERROR)
    ] == ["audit-4"]
    assert {event.conversation.key for event in log.query(event_type=AuditEventType.ERROR)} == {
        first.key,
        second.key,
    }
    assert log.query(conversation=conformance.make_ref(customer_id="cust-zzz")) == []


async def test_memory_approval_store_lists_pending_approvals() -> None:
    store = MemoryApprovalStore()
    ref = conformance.make_ref()

    await conformance.check_approval_store(store, ref)

    pending = Approval(id="approval-pending-1", conversation=ref, tool="crm_set_stage")
    await store.create(pending)
    assert [approval.id for approval in store.pending()] == [pending.id]
    assert pending.status is ApprovalStatus.PENDING

    decision = await store.decide(pending.id, "approved", "supervisor")
    assert decision.decided_by == "supervisor"
    assert store.pending() == []


@pytest.mark.parametrize("status", ["approved", "rejected"])
async def test_memory_approval_store_rejects_unknown_ids(
    status: Literal["approved", "rejected"],
) -> None:
    store = MemoryApprovalStore()

    assert await store.get("missing") is None
    with pytest.raises(LookupError):
        await store.decide("missing", status, "supervisor")
