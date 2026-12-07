"""The webhook authenticity guardrail: closed by default, audited when it blocks."""

from __future__ import annotations

from tests.contract.support import MemoryAuditLog
from tests.unit.guardrails.support import context

from agent_kit.domain import AuditEventType, Channel, ConversationRef
from agent_kit.guardrails.inbound.authenticity import (
    SIGNATURE_INVALID,
    UNIDENTIFIED_CUSTOMER,
    WebhookAuthenticity,
)

BODY = b'{"event":"message_created"}'
HEADERS = {"x-chatwoot-signature": "sha256=abc"}


def accepts(payload: bytes, headers: dict[str, str]) -> bool:
    return headers.get("x-chatwoot-signature") == "sha256=ok"


class TestCheck:
    async def test_a_signed_delivery_passes_without_an_audit_event(self) -> None:
        port = MemoryAuditLog()
        guard = WebhookAuthenticity(
            accepts, channel=Channel.WHATSAPP, channel_account_id="inbox-1", audit=port
        )

        assert await guard.check(BODY, {"x-chatwoot-signature": "sha256=ok"}) is True
        assert port.events == []

    async def test_an_unsigned_delivery_is_blocked_and_audited(self) -> None:
        port = MemoryAuditLog()
        guard = WebhookAuthenticity(
            accepts, channel=Channel.SMS, channel_account_id="+15550002222", audit=port
        )

        assert await guard.check(BODY, HEADERS) is False
        assert len(port.events) == 1
        event = port.events[0]
        assert event.type is AuditEventType.GUARDRAIL
        assert event.data == {
            "guardrail": "webhook_authenticity",
            "action": "block",
            "reason": SIGNATURE_INVALID,
            "severity": "warning",
        }
        assert event.conversation == ConversationRef(
            channel=Channel.SMS,
            channel_account_id="+15550002222",
            customer_id=UNIDENTIFIED_CUSTOMER,
        )

    async def test_a_rejected_delivery_needs_no_audit_sink(self) -> None:
        guard = WebhookAuthenticity(accepts, channel=Channel.SMS)

        assert await guard.check(BODY, HEADERS) is False

    async def test_a_closed_by_default_verifier_never_passes(self) -> None:
        guard = WebhookAuthenticity(lambda payload, headers: False, channel=Channel.EMAIL)

        assert await guard.check(BODY, {}) is False


class TestEvaluate:
    async def test_a_delivery_marked_unauthentic_blocks_the_turn(self) -> None:
        guard = WebhookAuthenticity(accepts, channel=Channel.SMS)

        decision = await guard.evaluate(context(authentic=False))

        assert decision.action == "block"
        assert decision.reason == SIGNATURE_INVALID

    async def test_an_authenticated_turn_is_permitted(self) -> None:
        guard = WebhookAuthenticity(accepts, channel=Channel.SMS)

        decision = await guard.evaluate(context(authentic=True))

        assert decision.action == "permit"
        assert decision.reason == "signature_verified"
