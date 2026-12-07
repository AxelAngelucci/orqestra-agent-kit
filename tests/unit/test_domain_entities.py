"""Unit tests for the pure domain entities, enums and value validation."""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from agent_kit.domain import (
    Approval,
    ApprovalStatus,
    Attachment,
    AttachmentKind,
    AuditEvent,
    AuditEventType,
    Booking,
    BookingStatus,
    BusinessProfile,
    Channel,
    Contact,
    Conversation,
    ConversationRef,
    Decision,
    HandoffSummary,
    InboundMessage,
    InboxStatus,
    JobKind,
    LeadCriteria,
    LeadQualification,
    Money,
    OutboundMessage,
    ProductPrice,
    QuoteDraft,
    ScheduledJob,
    Slot,
    Snippet,
    StockLevel,
    Temperature,
    ToolCallRecord,
    ToolStatus,
    temperature_for_score,
)

NOW = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)


def make_ref(channel: Channel = Channel.WHATSAPP) -> ConversationRef:
    return ConversationRef(
        channel=channel,
        channel_account_id="acct-1",
        customer_id="cust-1",
    )


class TestEnums:
    def test_channel_values_parse_from_strings(self) -> None:
        assert Channel("whatsapp") is Channel.WHATSAPP
        assert Channel("email") is Channel.EMAIL
        assert Channel("sms") is Channel.SMS
        assert [member.value for member in Channel] == ["whatsapp", "email", "sms"]

    def test_inbox_status_values_parse_from_strings(self) -> None:
        assert InboxStatus("pending") is InboxStatus.PENDING
        assert InboxStatus("open") is InboxStatus.OPEN

    def test_unknown_enum_value_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="telegram"):
            Channel("telegram")

    def test_str_enum_compares_equal_to_plain_string(self) -> None:
        assert Channel.EMAIL == "email"
        assert ToolStatus.NEEDS_APPROVAL == "needs_approval"

    @pytest.mark.parametrize(
        ("name", "value"),
        [
            (AttachmentKind.AUDIO, "audio"),
            (AttachmentKind.IMAGE, "image"),
            (AttachmentKind.FILE, "file"),
            (ToolStatus.OK, "ok"),
            (ToolStatus.ERROR, "error"),
            (ToolStatus.BLOCKED, "blocked"),
            (ToolStatus.NEEDS_APPROVAL, "needs_approval"),
            (BookingStatus.CONFIRMED, "confirmed"),
            (BookingStatus.CANCELLED, "cancelled"),
            (ApprovalStatus.PENDING, "pending"),
            (ApprovalStatus.APPROVED, "approved"),
            (ApprovalStatus.REJECTED, "rejected"),
            (JobKind.FOLLOW_UP, "follow_up"),
            (JobKind.REMINDER, "reminder"),
            (Temperature.HOT, "hot"),
            (Temperature.WARM, "warm"),
            (Temperature.COLD, "cold"),
        ],
    )
    def test_contract_enum_values(self, name: object, value: str) -> None:
        assert name == value

    def test_audit_event_types_match_the_agent_loop(self) -> None:
        assert {member.value for member in AuditEventType} == {
            "message",
            "decision",
            "tool_call",
            "latency",
            "error",
            "handoff",
            "approval",
            "guardrail",
        }


class TestMessages:
    def test_conversation_ref_has_a_stable_key(self) -> None:
        assert make_ref().key == "whatsapp:acct-1:cust-1"
        assert make_ref(Channel.EMAIL).key == "email:acct-1:cust-1"

    def test_conversation_ref_inbox_id_is_optional(self) -> None:
        assert make_ref().inbox_conversation_id is None
        ref = dataclasses.replace(make_ref(), inbox_conversation_id="42")
        assert ref.inbox_conversation_id == "42"

    def test_inbound_message_defaults_to_no_attachments(self) -> None:
        first = InboundMessage(
            id="msg-1",
            conversation=make_ref(),
            sender_id="cust-1",
            text="hola",
            received_at=NOW,
        )
        second = InboundMessage(
            id="msg-2",
            conversation=make_ref(),
            sender_id="cust-1",
            text="hola",
            received_at=NOW,
        )
        assert first.attachments == []
        first.attachments.append(Attachment(kind=AttachmentKind.AUDIO, url="https://a/1.ogg"))
        assert second.attachments == []

    def test_outbound_message_is_not_a_template_by_default(self) -> None:
        message = OutboundMessage(conversation=make_ref(), text="reply")
        assert message.is_template is False
        assert dataclasses.replace(message, is_template=True).is_template is True

    def test_attachment_requires_url_or_data(self) -> None:
        with pytest.raises(ValueError, match="url or data"):
            Attachment(kind=AttachmentKind.IMAGE)

    def test_attachment_accepts_url_or_inline_data(self) -> None:
        assert Attachment(kind=AttachmentKind.IMAGE, url="https://a/1.jpg").url
        inline = Attachment(kind=AttachmentKind.AUDIO, data="UklGRg==", transcription="hola")
        assert inline.data == "UklGRg=="
        assert inline.transcription == "hola"

    def test_conversation_is_frozen(self) -> None:
        conversation = Conversation(ref=make_ref(), history=(), updated_at=NOW)
        with pytest.raises(dataclasses.FrozenInstanceError):
            conversation.ref = make_ref(Channel.SMS)  # type: ignore[misc]


class TestContact:
    def test_contact_requires_a_reachable_identifier(self) -> None:
        with pytest.raises(ValueError, match="phone or email"):
            Contact(name="Ada Lovelace")

    def test_contact_defaults(self) -> None:
        contact = Contact(name="Ada", phone="+15550001111")
        assert contact.id is None
        assert contact.email is None
        assert contact.stage == "new"
        assert contact.labels == []
        assert contact.attributes == {}


class TestLeadQualification:
    @pytest.mark.parametrize(
        ("score", "expected"),
        [
            (100, Temperature.HOT),
            (70, Temperature.HOT),
            (69, Temperature.WARM),
            (40, Temperature.WARM),
            (39, Temperature.COLD),
            (0, Temperature.COLD),
        ],
    )
    def test_temperature_mapping(self, score: int, expected: Temperature) -> None:
        assert temperature_for_score(score) is expected

    @pytest.mark.parametrize("score", [-1, 101])
    def test_temperature_mapping_rejects_out_of_range_scores(self, score: int) -> None:
        with pytest.raises(ValueError, match="0 and 100"):
            temperature_for_score(score)

    def test_from_score_derives_the_temperature(self) -> None:
        qualification = LeadQualification.from_score(
            intention="test drive",
            criteria=LeadCriteria(need="SUV", budget="30k", urgency="high", decision_maker="yes"),
            score=85,
            suggested_stage="qualified",
            missing=["email"],
        )
        assert qualification.temperature is Temperature.HOT
        assert qualification.score == 85
        assert qualification.missing == ["email"]

    def test_score_out_of_range_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="0 and 100"):
            LeadQualification(
                intention="buy",
                criteria=LeadCriteria(),
                score=120,
                temperature=Temperature.HOT,
                suggested_stage="qualified",
            )


class TestDecision:
    def test_use_tool_requires_a_tool_name(self) -> None:
        with pytest.raises(ValueError, match="tool name"):
            Decision(action="use_tool", reasoning="look up stock")

    def test_use_tool_may_carry_arguments(self) -> None:
        decision = Decision(
            action="use_tool",
            reasoning="check stock",
            tool="erp_stock",
            tool_args={"product": "sedan"},
        )
        assert decision.tool_args == {"product": "sedan"}

    def test_respond_requires_a_reply(self) -> None:
        with pytest.raises(ValueError, match="reply"):
            Decision(action="respond", reasoning="answer directly")

    def test_handoff_may_name_a_delegate(self) -> None:
        decision = Decision(action="handoff", reasoning="needs a human", delegate="sales")
        assert decision.delegate == "sales"

    def test_unknown_action_is_rejected_at_runtime(self) -> None:
        with pytest.raises(ValueError, match="use_tool"):
            Decision(action="escalate", reasoning="invented")  # type: ignore[arg-type]


class TestTools:
    def test_tool_call_record_defaults(self) -> None:
        record = ToolCallRecord(tool="crm_find_contact")
        assert record.args == {}
        assert record.result is None
        assert record.status is ToolStatus.OK
        assert record.latency_ms == 0
        assert record.error is None

    def test_slot_requires_a_positive_duration(self) -> None:
        with pytest.raises(ValueError, match="end"):
            Slot(start=NOW, end=NOW, service="oil change")

    def test_booking_defaults_to_confirmed(self) -> None:
        booking = Booking(
            id="booking-1",
            slot=Slot(start=NOW, end=NOW + timedelta(hours=1), service="oil change"),
            contact_id="cust-1",
        )
        assert booking.status is BookingStatus.CONFIRMED

    def test_quote_draft_requires_positive_quantity(self) -> None:
        with pytest.raises(ValueError, match="quantity"):
            QuoteDraft(product="sedan", quantity=0, customer_id="cust-1")

    def test_quote_draft_notes_are_optional(self) -> None:
        assert QuoteDraft(product="sedan", quantity=2, customer_id="cust-1").notes == ""

    def test_erp_value_objects_are_frozen(self) -> None:
        level = StockLevel(product="sedan", quantity=3, available=True)
        with pytest.raises(dataclasses.FrozenInstanceError):
            level.quantity = 2  # type: ignore[misc]
        assert ProductPrice(product="sedan", amount=Decimal("15000.00"), currency="USD").amount
        assert Money(amount=Decimal("10.00"), currency="USD").currency == "USD"

    def test_snippet_defaults(self) -> None:
        snippet = Snippet(text="La garantia es de 3 anos.")
        assert snippet.id is None
        assert snippet.source is None
        assert snippet.score is None


class TestHandoffAndAudit:
    def test_handoff_summary_summarises_the_conversation(self) -> None:
        summary = HandoffSummary(
            who="Ada, prospect",
            wants="test drive",
            stage_and_score="qualified / 85",
            offered=["sedan"],
            requested=["weekend slot"],
            suggested_next_step="call back tomorrow",
            labels=["hot-lead"],
        )
        assert summary.labels == ["hot-lead"]
        assert summary.requested == ["weekend slot"]

    def test_approval_starts_pending_and_has_no_decider(self) -> None:
        approval = Approval(
            id="approval-1",
            conversation=make_ref(),
            tool="erp_create_quote",
            args={"product": "sedan"},
        )
        assert approval.status is ApprovalStatus.PENDING
        assert approval.decided_by is None

    def test_audit_event_timestamp_is_timezone_aware(self) -> None:
        event = AuditEvent(
            id="event-1",
            conversation=make_ref(),
            type=AuditEventType.MESSAGE,
            data={"direction": "inbound"},
        )
        assert event.at.tzinfo is not None
        assert event.duration_ms is None

    def test_scheduled_job_kind_and_payload(self) -> None:
        job = ScheduledJob(
            id="job-1",
            conversation=make_ref(),
            kind=JobKind.FOLLOW_UP,
            due=NOW,
            payload={"step": 1},
        )
        assert job.kind == "follow_up"
        assert job.payload == {"step": 1}


class TestBusinessProfileReexport:
    def test_business_profile_is_importable_from_domain(self) -> None:
        assert BusinessProfile.from_markdown("# Negocio\n").raw_markdown == "# Negocio\n"
