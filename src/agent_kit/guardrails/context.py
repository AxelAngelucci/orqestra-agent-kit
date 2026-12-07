"""What a guardrail knows about the turn it is judging.

The context is a frozen snapshot built by whoever runs the stage: the service for the
inbound, tool and outbound stages, the decider guard for the model stage. It carries
only data (no ports), so a guardrail stays a pure rule and the tests can build one
without wiring anything.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from agent_kit.config import Settings
from agent_kit.domain.business import BusinessProfile
from agent_kit.domain.channel import InboxStatus
from agent_kit.domain.conversation import Message
from agent_kit.domain.messages import ConversationRef, InboundMessage
from agent_kit.domain.tools import ToolCallRecord


@dataclass(frozen=True, slots=True)
class GuardrailContext:
    """One turn, as the guardrails see it."""

    conversation: ConversationRef
    now: datetime
    #: The batch being processed (inbound stage) or the transcript tail (tool stage).
    messages: Sequence[InboundMessage] = ()
    #: The stored transcript, outbound replies included (rate limits count those).
    history: Sequence[Message] = ()
    business: BusinessProfile | None = None
    settings: Settings | None = None
    #: Who owns the conversation right now (``OPEN`` means a human took over).
    status: InboxStatus = InboxStatus.PENDING
    #: The reply text, at the outbound stage.
    reply: str | None = None
    #: The tool about to run, at the tool stage.
    tool: str | None = None
    tool_args: Mapping[str, Any] = field(default_factory=dict)
    #: Tool calls already made by this turn (the outbound price rule reads their results).
    tool_calls: Sequence[ToolCallRecord] = ()
    #: Model calls already spent by this turn and by today (model stage).
    model_calls_this_turn: int = 0
    model_calls_today: int = 0
    #: ``timeout`` or ``error`` when the last model call failed.
    model_failure: str | None = None
    #: Whether the reply composer can be asked to write the reply again.
    can_recompose: bool = False
    compose_retries: int = 0
    #: ``False`` only when a channel gateway says the delivery is not signed.
    authentic: bool | None = None

    def inbound_text(self) -> str:
        """The customer text of this batch, one message per line."""
        return "\n".join(message.text for message in self.messages)

    def customer_ids(self) -> tuple[str, ...]:
        """Every identifier of the customer: the conversation one and the senders'."""
        ids = {self.conversation.customer_id, *(message.sender_id for message in self.messages)}
        return tuple(sorted(identifier for identifier in ids if identifier))


__all__ = ["GuardrailContext"]
