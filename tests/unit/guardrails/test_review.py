"""The handoff review: what the audit log says about the human side of the business."""

from __future__ import annotations

import subprocess
import sys
from datetime import UTC, datetime, timedelta

from tests.contract.support import MemoryAuditLog

from agent_kit.domain import (
    AuditEvent,
    AuditEventType,
    Channel,
    ConversationRef,
    HandoffSummary,
    InboundMessage,
    OutboundMessage,
    ToolCallRecord,
    ToolStatus,
)
from agent_kit.guardrails.evals.review import HandoffReview, review, summarize
from agent_kit.observability.events import (
    handoff_event,
    message_event,
    skip_event,
    tool_call_event,
)

NOW = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
DAYS = 7


def ref(customer: str) -> ConversationRef:
    return ConversationRef(
        channel=Channel.WHATSAPP, channel_account_id="acct", customer_id=customer
    )


def inbound(conversation: ConversationRef, at: datetime, text: str = "hola") -> InboundMessage:
    return InboundMessage(
        id=f"in-{conversation.customer_id}-{at.timestamp()}",
        conversation=conversation,
        sender_id=conversation.customer_id,
        text=text,
        received_at=at,
    )


def outbound(conversation: ConversationRef, text: str = "dale") -> OutboundMessage:
    return OutboundMessage(conversation=conversation, text=text)


def summary(*labels: str) -> HandoffSummary:
    return HandoffSummary(
        who="Ana",
        wants="una camioneta",
        stage_and_score="qualified / 80",
        labels=list(labels),
    )


def at(event: AuditEvent, moment: datetime) -> AuditEvent:
    """Pin the timestamp of a built event (the builders stamp ``now``)."""
    return AuditEvent(
        id=event.id,
        conversation=event.conversation,
        type=event.type,
        data=dict(event.data),
        at=moment,
        duration_ms=event.duration_ms,
    )


def seeded_events() -> list[AuditEvent]:
    abuse, rate, waiting, sold = (ref(f"+54911000000{n}") for n in (1, 2, 3, 4))
    events: list[AuditEvent] = []

    # Two conversations answered quickly and then handed to a person.
    started = NOW - timedelta(days=6)
    events.append(at(message_event(abuse, inbound(abuse, started), direction="in"), started))
    events.append(
        at(
            message_event(abuse, outbound(abuse), direction="out"),
            started + timedelta(seconds=30),
        )
    )
    events.append(at(handoff_event(abuse, summary("handoff", "abuse")), started))

    second = started + timedelta(hours=1)
    events.append(at(message_event(rate, inbound(rate, second), direction="in"), second))
    events.append(
        at(
            message_event(rate, outbound(rate), direction="out"),
            second + timedelta(seconds=90),
        )
    )
    events.append(at(handoff_event(rate, summary("handoff", "rate_limit", "hot")), second))

    # A message that arrived while the agent was off and never got an answer.
    night = NOW - timedelta(days=2)
    events.append(at(message_event(waiting, inbound(waiting, night), direction="in"), night))
    events.append(
        at(
            skip_event(waiting, what="team_hours", reason="team_window", mode="handoff"),
            night,
        )
    )

    # A conversation that reserved two appointments, cancelled one and reached a quote.
    sold_start = NOW - timedelta(days=3)
    events.append(at(message_event(sold, inbound(sold, sold_start), direction="in"), sold_start))
    events.append(
        at(
            message_event(sold, outbound(sold), direction="out"),
            sold_start + timedelta(seconds=60),
        )
    )
    events.append(
        at(
            tool_call_event(
                sold,
                ToolCallRecord(
                    tool="calendar_reserve",
                    args={"service": "test-drive"},
                    result={"booking_id": "booking-1"},
                    latency_ms=5,
                ),
            ),
            sold_start,
        )
    )
    events.append(
        at(
            tool_call_event(
                sold,
                ToolCallRecord(
                    tool="calendar_reserve",
                    args={"service": "test-drive"},
                    result={"booking_id": "booking-2"},
                    latency_ms=5,
                ),
            ),
            sold_start,
        )
    )
    events.append(
        at(
            tool_call_event(
                sold,
                ToolCallRecord(
                    tool="calendar_cancel",
                    args={"booking_id": "booking-1"},
                    result={"cancelled": True},
                    latency_ms=5,
                ),
            ),
            sold_start,
        )
    )
    events.append(
        at(
            tool_call_event(
                sold,
                ToolCallRecord(
                    tool="erp_create_quote",
                    args={"product": "camioneta"},
                    result={"quote_id": "quote-1"},
                    latency_ms=5,
                ),
            ),
            sold_start,
        )
    )

    # Out of the window: counted nowhere.
    ancient = NOW - timedelta(days=30)
    events.append(at(handoff_event(waiting, summary("handoff", "off_topic")), ancient))
    events.append(at(message_event(waiting, inbound(waiting, ancient), direction="in"), ancient))

    # An out-of-band notification carries a synthetic conversation: not a handoff.
    events.append(
        at(
            AuditEvent(
                id="notification-1",
                conversation=ConversationRef(
                    channel=Channel.SMS,
                    channel_account_id="notifier",
                    customer_id="ops@example.com",
                ),
                type=AuditEventType.HANDOFF,
                data={"recipient": "ops@example.com", "text": "nuevo", "link": None},
            ),
            started,
        )
    )

    # A failed tool call is not a booking.
    events.append(
        at(
            tool_call_event(
                sold,
                ToolCallRecord(
                    tool="calendar_reserve",
                    args={},
                    status=ToolStatus.ERROR,
                    error="calendar down",
                ),
            ),
            sold_start,
        )
    )
    return events


class TestSummarize:
    def review(self) -> HandoffReview:
        return summarize(seeded_events(), days=DAYS, now=NOW)

    def test_the_window_is_the_requested_number_of_days(self) -> None:
        report = self.review()

        assert report.days == DAYS
        assert report.since == NOW - timedelta(days=DAYS)

    def test_handoffs_are_counted_by_reason(self) -> None:
        report = self.review()

        assert dict(report.handoffs) == {"abuse": 1, "rate_limit": 1}

    def test_the_customers_with_more_handoffs_come_first(self) -> None:
        report = self.review()

        assert [count for _, count in report.top_customers] == [1, 1]
        assert {customer for customer, _ in report.top_customers} == {
            "+549110000001",
            "+549110000002",
        }

    def test_the_first_response_time_is_the_average_of_the_answered_conversations(self) -> None:
        report = self.review()

        assert report.first_response_conversations == 3
        assert report.first_response_average_seconds == 60.0

    def test_messages_without_an_answer_while_the_agent_was_off_are_counted(self) -> None:
        assert self.review().unanswered_outside_hours == 1

    def test_leads_that_ended_waiting_for_a_follow_up_are_counted(self) -> None:
        assert self.review().leads_without_follow_up == 1

    def test_kept_appointments_are_the_reservations_that_were_not_cancelled(self) -> None:
        report = self.review()

        assert report.appointments_reserved == 2
        assert report.appointments_cancelled == 1
        assert report.kept_appointments == 1

    def test_the_conversion_proxy_counts_the_conversations_that_reached_a_quote(self) -> None:
        assert self.review().conversions == 1

    def test_an_empty_window_reports_zeros(self) -> None:
        report = summarize([], days=DAYS, now=NOW)

        assert dict(report.handoffs) == {}
        assert report.top_customers == ()
        assert report.first_response_average_seconds is None
        assert report.first_response_conversations == 0
        assert report.leads_without_follow_up == 0
        assert report.conversions == 0

    def test_the_text_report_names_every_section(self) -> None:
        rendered = self.review().render()

        assert "Handoff review" in rendered
        assert "abuse" in rendered
        assert "rate_limit" in rendered
        assert "first response" in rendered
        assert "outside hours" in rendered
        assert "follow-up" in rendered
        assert "appointments kept" in rendered
        assert "conversion proxy" in rendered


class TestReviewReader:
    async def test_it_reads_the_audit_log_through_the_optional_capability(self) -> None:
        audit = MemoryAuditLog()
        for event in seeded_events():
            await audit.record(event)

        report = await review(audit, days=DAYS, now=NOW)

        assert dict(report.handoffs) == {"abuse": 1, "rate_limit": 1}
        assert report.conversions == 1

    async def test_an_unreadable_sink_reports_an_empty_window(self) -> None:
        class PlainAudit:
            async def record(self, event: object) -> None:
                del event

        report = await review(PlainAudit(), days=DAYS, now=NOW)

        assert dict(report.handoffs) == {}


def test_the_cli_runs() -> None:
    completed = subprocess.run(
        [sys.executable, "-m", "agent_kit.guardrails.evals.review", "--days", "7"],
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "Handoff review" in completed.stdout
