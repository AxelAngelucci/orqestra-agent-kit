"""Inbox port: optional human inbox (Chatwoot) used for handoff."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol, runtime_checkable

from agent_kit.domain.channel import InboxStatus
from agent_kit.domain.handoff import HandoffSummary
from agent_kit.domain.messages import ConversationRef


@runtime_checkable
class Inbox(Protocol):
    """Human inbox operations for the pending/open state cycle.

    Handoff to a human is ``set_status(OPEN)`` plus a private note and labels;
    handing the conversation back to the bot is ``set_status(PENDING)``. Deployments
    without an inbox use ``None`` instead of this port.
    """

    async def set_status(self, ref: ConversationRef, status: InboxStatus) -> None:
        """Move the conversation between ``PENDING`` (bot) and ``OPEN`` (human)."""
        ...

    async def add_private_note(self, ref: ConversationRef, text: str) -> None:
        """Add an internal note no customer can see (handoff summary)."""
        ...

    async def add_labels(self, ref: ConversationRef, labels: Sequence[str]) -> None:
        """Attach labels (lead temperature, handoff reason...) to the conversation."""
        ...

    async def notify_human(self, ref: ConversationRef, summary: HandoffSummary) -> None:
        """Notify a human that the conversation needs attention."""
        ...


__all__ = ["Inbox"]
