"""Audit event builders and the recorder that writes them to the audit port."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from tests.contract.support import MemoryAuditLog

from agent_kit.domain import (
    Approval,
    AuditEventType,
    Channel,
    ConversationRef,
    Decision,
    HandoffSummary,
    InboundMessage,
    OutboundMessage,
    ToolCallRecord,
    ToolStatus,
)
from agent_kit.observability.events import (
    approval_event,
    decision_event,
    error_event,
    handoff_event,
    latency_event,
    message_event,
    tool_call_event,
)
from agent_kit.observability.recorder import AuditRecorder

REF = ConversationRef(channel=Channel.WHATSAPP, channel_account_id="acct-1", customer_id="+54911")
NOW = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)


def test_message_event_carries_direction_and_text() -> None:
    inbound = InboundMessage(
        id="msg-1",
        conversation=REF,
        sender_id="+54911",
        text="hola",
        received_at=NOW,
    )
    event = message_event(REF, inbound, direction="in")

    assert event.type is AuditEventType.MESSAGE
    assert event.conversation == REF
    assert event.data["direction"] == "in"
    assert event.data["text"] == "hola"
    assert event.data["message_id"] == "msg-1"
    assert event.id


def test_outbound_message_event_uses_outbound_text() -> None:
    outbound = OutboundMessage(conversation=REF, text="te espero")
    event = message_event(REF, outbound, direction="out")

    assert event.type is AuditEventType.MESSAGE
    assert event.data["text"] == "te espero"
    assert event.data["direction"] == "out"


def test_decision_event_records_action_and_reasoning() -> None:
    decision = Decision(action="respond", reasoning="answered the stock question", reply="hay 3")
    event = decision_event(REF, decision)

    assert event.type is AuditEventType.DECISION
    assert event.data["action"] == "respond"
    assert event.data["reasoning"] == "answered the stock question"


def test_tool_call_event_records_status_and_arguments() -> None:
    record = ToolCallRecord(
        tool="erp_stock",
        args={"product": "sedan"},
        result={"quantity": 3},
        status=ToolStatus.OK,
        latency_ms=12,
    )
    event = tool_call_event(REF, record)

    assert event.type is AuditEventType.TOOL_CALL
    assert event.data["tool"] == "erp_stock"
    assert event.data["args"] == {"product": "sedan"}
    assert event.data["status"] == "ok"
    assert event.duration_ms == 12


def test_tool_call_event_marks_errors() -> None:
    record = ToolCallRecord(tool="erp_stock", status=ToolStatus.ERROR, error="boom")
    event = tool_call_event(REF, record)

    assert event.data["error"] == "boom"
    assert event.data["status"] == "error"


def test_error_event_names_where_it_happened() -> None:
    event = error_event(REF, "tool exploded", where="herramienta")

    assert event.type is AuditEventType.ERROR
    assert event.data["error"] == "tool exploded"
    assert event.data["where"] == "herramienta"


def test_handoff_event_summarises_who_and_why() -> None:
    summary = HandoffSummary(
        who="+54911",
        wants="camioneta usada",
        stage_and_score="warm 55",
        labels=["handoff"],
    )
    event = handoff_event(REF, summary)

    assert event.type is AuditEventType.HANDOFF
    assert event.data["who"] == "+54911"
    assert event.data["wants"] == "camioneta usada"
    assert event.data["labels"] == ["handoff"]


def test_approval_event_records_tool_and_status() -> None:
    approval = Approval(id="approval-1", conversation=REF, tool="erp_create_quote")
    event = approval_event(REF, approval)

    assert event.type is AuditEventType.APPROVAL
    assert event.data["approval_id"] == "approval-1"
    assert event.data["tool"] == "erp_create_quote"
    assert event.data["status"] == "pending"


def test_latency_event_records_the_node() -> None:
    event = latency_event(REF, node="decidir", duration_ms=42)

    assert event.type is AuditEventType.LATENCY
    assert event.data["node"] == "decidir"
    assert event.duration_ms == 42


def test_event_ids_are_unique() -> None:
    first = error_event(REF, "one", where="decidir")
    second = error_event(REF, "one", where="decidir")

    assert first.id != second.id


async def test_recorder_writes_every_event_to_the_audit_port() -> None:
    audit = MemoryAuditLog()
    recorder = AuditRecorder(audit)

    event = await recorder.record(error_event(REF, "boom", where="verificar"))

    assert audit.events == [event]
    assert recorder.events == [event]


async def test_recorder_measure_emits_a_latency_event_with_duration() -> None:
    audit = MemoryAuditLog()
    recorder = AuditRecorder(audit)

    async with recorder.measure(conversation=REF, node="herramienta"):
        pass

    assert [event.type for event in audit.events] == [AuditEventType.LATENCY]
    latency = audit.events[0]
    assert latency.data["node"] == "herramienta"
    assert latency.duration_ms is not None
    assert latency.duration_ms >= 0


async def test_child_recorder_collects_without_sharing_the_buffer() -> None:
    audit = MemoryAuditLog()
    recorder = AuditRecorder(audit)
    child = recorder.child()

    await recorder.record(error_event(REF, "parent", where="contexto"))
    await child.record(error_event(REF, "child", where="contexto"))

    assert [event.data["error"] for event in recorder.events] == ["parent"]
    assert [event.data["error"] for event in child.events] == ["child"]
    assert len(audit.events) == 2


async def test_recorder_measure_emits_error_event_when_the_block_raises() -> None:
    audit = MemoryAuditLog()
    recorder = AuditRecorder(audit)

    with pytest.raises(RuntimeError, match="kaboom"):
        async with recorder.measure(conversation=REF, node="responder"):
            raise RuntimeError("kaboom")

    types = [event.type for event in audit.events]
    assert AuditEventType.ERROR in types
    assert AuditEventType.LATENCY in types
