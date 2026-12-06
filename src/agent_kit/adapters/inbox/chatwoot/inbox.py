"""Chatwoot implementation of the ``Inbox`` port.

The pending/open cycle of the video is exactly Chatwoot's: a conversation is
``pending`` while the bot owns it, a human takes over by opening it, and handing it
back to the bot sets it ``pending`` again. Handoff is ``set_status(OPEN)`` plus a
private note that mentions the humans who should pick it up.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from agent_kit.adapters.inbox.chatwoot.client import ChatwootClient
from agent_kit.adapters.inbox.chatwoot.refs import ChatwootRefResolver
from agent_kit.domain.channel import InboxStatus
from agent_kit.domain.handoff import HandoffSummary
from agent_kit.domain.messages import ConversationRef

DEFAULT_MENTION = "admins"


@dataclass(frozen=True, slots=True)
class ChatwootInbox:
    """Human inbox backed by Chatwoot conversations.

    Args:
        client: Chatwoot API client of the account that owns the inbox.
        ref_resolver: maps conversation refs to Chatwoot conversation ids.
        mention: handle mentioned in handoff notes (``@<mention>``); a team name by
            default, or a single agent. ``None`` disables the mention.
    """

    client: ChatwootClient
    ref_resolver: ChatwootRefResolver
    mention: str | None = DEFAULT_MENTION

    async def set_status(self, ref: ConversationRef, status: InboxStatus) -> None:
        """Move the conversation between ``PENDING`` (bot) and ``OPEN`` (human)."""
        await self.client.toggle_status(self.ref_resolver.chatwoot_id(ref), status)

    async def add_private_note(self, ref: ConversationRef, text: str) -> None:
        """Post an internal note no customer can see."""
        await self.client.create_message(self.ref_resolver.chatwoot_id(ref), text, private=True)

    async def add_labels(self, ref: ConversationRef, labels: Sequence[str]) -> None:
        """Attach labels to the conversation."""
        await self.client.add_labels(self.ref_resolver.chatwoot_id(ref), list(labels))

    async def notify_human(self, ref: ConversationRef, summary: HandoffSummary) -> None:
        """Post the handoff summary as a private note (plus its labels)."""
        conversation_id = self.ref_resolver.chatwoot_id(ref)
        await self.client.create_message(
            conversation_id, self._handoff_note(conversation_id, summary), private=True
        )
        if summary.labels:
            await self.client.add_labels(conversation_id, summary.labels)

    def _handoff_note(self, conversation_id: str, summary: HandoffSummary) -> str:
        lines = [
            "Handoff needed",
            f"Who: {summary.who}",
            f"Wants: {summary.wants}",
            f"Stage and score: {summary.stage_and_score}",
        ]
        if summary.offered:
            lines.append(f"Offered: {', '.join(summary.offered)}")
        if summary.requested:
            lines.append(f"Requested: {', '.join(summary.requested)}")
        if summary.suggested_next_step:
            lines.append(f"Suggested next step: {summary.suggested_next_step}")
        lines.append(f"Conversation: {self.client.conversation_url(conversation_id)}")
        if self.mention:
            lines.append(f"@{self.mention.lstrip('@')}")
        return "\n".join(lines)


__all__ = ["DEFAULT_MENTION", "ChatwootInbox"]
