"""The bytes a channel sends, and whether they really came from that channel."""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping

from agent_kit.domain.channel import Channel
from agent_kit.domain.messages import ConversationRef
from agent_kit.guardrails.base import (
    GuardrailDecision,
    block,
    guardrail_event,
    permit,
)
from agent_kit.guardrails.context import GuardrailContext
from agent_kit.observability.recorder import peek_recorder
from agent_kit.ports.audit import AuditLog

logger = logging.getLogger(__name__)

#: Name of the guardrail, also the ``guardrail`` key of its audit events.
AUTHENTICITY = "webhook_authenticity"

#: Reason recorded when a delivery is not signed by the channel.
SIGNATURE_INVALID = "signature_invalid"

#: Customer id used for a delivery we could not identify (it failed authentication).
UNIDENTIFIED_CUSTOMER = "unidentified"

#: A channel's verifier: raw body plus headers in, "this is genuine" out.
Verifier = Callable[[bytes, Mapping[str, str]], bool]


class WebhookAuthenticity:
    """Inbound: the delivery must be signed by the channel before anything runs.

    Each channel gateway keeps its own cryptographic verifier (Chatwoot's strict
    ``timestamp.body`` HMAC, Meta's ``X-Hub-Signature-256``, Twilio's URL-plus-params
    HMAC) and hands it to this guardrail, which owns the *rule*: an unverified
    delivery is a ``block`` and it is audited as such. The gateway keeps its own
    reaction to a block (drop the payload, or raise ``InvalidSignatureError``), which
    is why the HTTP answer stays ``200``: senders must not retry a forged delivery.
    """

    name = AUTHENTICITY

    def __init__(
        self,
        verifier: Verifier,
        *,
        channel: Channel,
        channel_account_id: str = UNIDENTIFIED_CUSTOMER,
        audit: AuditLog | None = None,
    ) -> None:
        self._verifier = verifier
        self._channel = channel
        self._channel_account_id = channel_account_id
        self._audit = audit

    async def check(self, payload: bytes, headers: Mapping[str, str]) -> bool:
        """Return the verifier's verdict, auditing a ``block`` when it says no."""
        if self._verifier(payload, headers):
            return True
        await self._record(self.decision(reason=SIGNATURE_INVALID))
        logger.warning("rejected an unsigned %s webhook delivery", self._channel.value)
        return False

    def decision(self, *, reason: str = SIGNATURE_INVALID) -> GuardrailDecision:
        """The decision this guardrail takes for a delivery (``block`` unless signed)."""
        return block(self.name, reason, severity="warning")

    async def evaluate(self, context: GuardrailContext) -> GuardrailDecision:
        """Judge an already parsed turn: ``authentic is False`` blocks it."""
        if context.authentic is False:
            return self.decision(reason=SIGNATURE_INVALID)
        return permit(self.name, reason="signature_verified" if context.authentic else "")

    # --- internals --------------------------------------------------------

    async def _record(self, decision: GuardrailDecision) -> None:
        """Audit one decision, through the run recorder when there is one."""
        event = guardrail_event(self._conversation(), decision)
        recorder = peek_recorder()
        if recorder is not None:
            await recorder.record(event)
        elif self._audit is not None:
            await self._audit.record(event)

    def _conversation(self) -> ConversationRef:
        """A ref for the rejected delivery: the channel, but an unidentified customer."""
        return ConversationRef(
            channel=self._channel,
            channel_account_id=self._channel_account_id,
            customer_id=UNIDENTIFIED_CUSTOMER,
        )


__all__ = [
    "AUTHENTICITY",
    "SIGNATURE_INVALID",
    "UNIDENTIFIED_CUSTOMER",
    "Verifier",
    "WebhookAuthenticity",
]
