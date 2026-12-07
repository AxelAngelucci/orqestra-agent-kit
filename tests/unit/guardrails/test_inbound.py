"""The inbound guardrails: blocked contacts, human in control, rate limits, availability."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from tests.contract.support import MemoryAuditLog, MemoryConversationStore
from tests.unit.guardrails.support import (
    AGENT_HOURS,
    NOW,
    TEAM_HOURS,
    context,
    inbound,
    scheduled_business,
)

from agent_kit.adapters.store.memory import MemoryAuditLog as ReadableAuditLog
from agent_kit.domain import AuditEventType, Channel, ConversationRef, InboxStatus
from agent_kit.domain.messages import OutboundMessage
from agent_kit.guardrails.inbound.availability import Availability
from agent_kit.guardrails.inbound.blocked_contacts import BlockedContacts, normalize_contact
from agent_kit.guardrails.inbound.human_in_control import HumanInControl
from agent_kit.guardrails.inbound.rate_limit import RateLimit


class TestBlockedContacts:
    async def test_a_blocked_phone_number_blocks_the_turn(self) -> None:
        guard = BlockedContacts(["+54 9 11 5555-0000"])

        decision = await guard.evaluate(context(customer_id="5491155550000"))

        assert decision.action == "block"
        assert decision.reason == "blocked_contact"
        assert decision.severity == "warning"
        assert decision.guardrail == "blocked_contacts"

    async def test_a_blocked_email_blocks_the_turn(self) -> None:
        guard = BlockedContacts(["Proveedor@Example.com"])

        decision = await guard.evaluate(
            context(
                text=None,
                messages=[
                    inbound("hola").__class__(
                        id="m-1",
                        conversation=ConversationRef(
                            channel=Channel.EMAIL,
                            channel_account_id="inbox",
                            customer_id="proveedor@example.com",
                        ),
                        sender_id="proveedor@example.com",
                        text="hola",
                        received_at=NOW,
                    )
                ],
            )
        )

        assert decision.action == "block"

    async def test_the_sender_id_is_checked_as_well_as_the_conversation(self) -> None:
        guard = BlockedContacts(["+5491100000000"])
        message = inbound("hola")

        decision = await guard.evaluate(context(text=None, messages=[message], customer_id="x"))

        assert decision.action == "block"

    async def test_any_other_contact_is_permitted(self) -> None:
        guard = BlockedContacts(["+5491155550000"])

        decision = await guard.evaluate(context(customer_id="+5491100000000"))

        assert decision.action == "permit"
        assert decision.reason == "contact_allowed"

    def test_phones_compare_by_their_digits_and_emails_case_insensitively(self) -> None:
        assert normalize_contact("+54 (9) 11-5555 0000") == "5491155550000"
        assert normalize_contact("  VENTAS@Example.com ") == "ventas@example.com"


class TestHumanInControl:
    async def test_an_open_conversation_is_blocked_with_an_info_severity(self) -> None:
        decision = await HumanInControl().evaluate(context(status=InboxStatus.OPEN))

        assert decision.action == "block"
        assert decision.reason == "human_in_control"
        assert decision.severity == "info"

    async def test_a_pending_conversation_is_permitted(self) -> None:
        decision = await HumanInControl().evaluate(context(status=InboxStatus.PENDING))

        assert decision.action == "permit"

    def test_the_rule_is_the_single_predicate_the_worker_calls(self) -> None:
        assert HumanInControl.holds(InboxStatus.OPEN) is True
        assert HumanInControl.holds(InboxStatus.PENDING) is False


class TestRateLimit:
    async def test_under_the_limits_the_turn_continues(self) -> None:
        store = MemoryConversationStore()
        port = MemoryAuditLog()
        await store.append_history(
            _ref(), [OutboundMessage(conversation=_ref(), text="Hola, ¿qué buscás?")]
        )
        guard = RateLimit(store=store, audit=port)

        decision = await guard.evaluate(
            context(history=(OutboundMessage(conversation=_ref(), text="a"),))
        )

        assert decision.action == "permit"
        assert decision.reason == "under_limit"

    async def test_the_per_conversation_cap_hands_off(self) -> None:
        store = MemoryConversationStore()
        replies = [
            OutboundMessage(conversation=_ref(), text=f"reply {index}") for index in range(3)
        ]
        await store.append_history(_ref(), replies)
        guard = RateLimit(store=store, audit=MemoryAuditLog(), max_replies_per_conversation=3)

        decision = await guard.evaluate(context())

        assert decision.action == "handoff"
        assert decision.reason == "rate_limit"

    async def test_the_daily_cap_adds_up_every_conversation_of_the_customer(self) -> None:
        store = MemoryConversationStore()
        port = ReadableAuditLog()
        other = _ref(channel_account_id="acct-2")
        for conversation in (_ref(), other):
            await store.append_history(
                conversation, [OutboundMessage(conversation=conversation, text="hola")]
            )
            await port.record(
                _message_event(conversation, direction="out", at=NOW - timedelta(hours=1))
            )
        guard = RateLimit(
            store=store,
            audit=port,
            max_replies_per_customer_per_day=2,
            max_replies_per_conversation=10,
        )

        decision = await guard.evaluate(
            context(history=(OutboundMessage(conversation=_ref(), text="x"),))
        )

        assert decision.action == "handoff"
        assert decision.reason == "rate_limit"

    async def test_yesterdays_replies_do_not_count_towards_todays_cap(self) -> None:
        store = MemoryConversationStore()
        port = ReadableAuditLog()
        yesterday = datetime(2026, 1, 14, 23, 0, tzinfo=UTC)
        await store.append_history(_ref(), [OutboundMessage(conversation=_ref(), text="hola")])
        await port.record(_message_event(_ref(), direction="out", at=yesterday))
        await port.record(_message_event(_ref(), direction="out", at=NOW - timedelta(hours=2)))
        guard = RateLimit(store=store, audit=port, max_replies_per_customer_per_day=3)

        decision = await guard.evaluate(context())

        assert decision.action == "permit"

    async def test_inbound_messages_do_not_count_as_replies(self) -> None:
        store = MemoryConversationStore()
        port = ReadableAuditLog()
        await store.append_history(_ref(), [inbound("hola")])
        await port.record(_message_event(_ref(), direction="in", at=NOW))
        guard = RateLimit(store=store, audit=port, max_replies_per_customer_per_day=1)

        decision = await guard.evaluate(context(history=(inbound("hola"),)))

        assert decision.action == "permit"

    async def test_without_a_readable_audit_sink_the_transcript_is_counted(self) -> None:
        store = MemoryConversationStore()
        await store.append_history(_ref(), [OutboundMessage(conversation=_ref(), text="hola")])
        guard = RateLimit(store=store, audit=None, max_replies_per_customer_per_day=1)

        decision = await guard.evaluate(
            context(history=(OutboundMessage(conversation=_ref(), text="x"),))
        )

        assert decision.action == "handoff"


class TestAvailability:
    async def test_the_agent_window_permits_the_turn(self) -> None:
        guard = Availability()

        decision = await guard.evaluate(context(business=scheduled_business(), now=AGENT_HOURS))

        assert decision.action == "permit"
        assert decision.reason == "agent_window"

    async def test_team_hours_with_handoff_hands_the_batch_over(self) -> None:
        decision = await Availability().evaluate(
            context(business=scheduled_business(), now=TEAM_HOURS)
        )

        assert decision.action == "handoff"
        assert decision.reason == "team_window"
        assert decision.severity == "info"

    async def test_team_hours_with_silent_blocks_without_an_answer(self) -> None:
        decision = await Availability().evaluate(
            context(business=scheduled_business(behavior="silent"), now=TEAM_HOURS)
        )

        assert decision.action == "block"
        assert decision.reason == "team_window"

    async def test_always_permits_at_any_hour(self) -> None:
        decision = await Availability().evaluate(
            context(business=scheduled_business(availability="always"), now=TEAM_HOURS)
        )

        assert decision.action == "permit"
        assert decision.reason == "always"

    async def test_without_a_business_the_turn_is_permitted(self) -> None:
        decision = await Availability().evaluate(context(business=None))

        assert decision.action == "permit"


def _ref(
    *, channel_account_id: str = "acct-1", customer_id: str = "+5491100000000"
) -> ConversationRef:
    return ConversationRef(
        channel=Channel.WHATSAPP,
        channel_account_id=channel_account_id,
        customer_id=customer_id,
    )


def _message_event(conversation: ConversationRef, *, direction: str, at: datetime):  # type: ignore[no-untyped-def]
    from agent_kit.domain.audit import AuditEvent

    return AuditEvent(
        id=f"{direction}-{at.timestamp()}",
        conversation=conversation,
        type=AuditEventType.MESSAGE,
        data={"direction": direction},
        at=at,
    )
