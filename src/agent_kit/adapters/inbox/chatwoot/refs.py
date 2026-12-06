"""Mapping between Chatwoot conversations and domain conversation references.

The domain never carries Chatwoot ids in its keys: a conversation is identified by
channel, receiving account and customer. Chatwoot's conversation id is kept in
``ConversationRef.inbox_conversation_id`` so replies and status changes can address
the right conversation.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from agent_kit.domain.channel import Channel
from agent_kit.domain.messages import ConversationRef


@dataclass(frozen=True, slots=True)
class ChatwootConversation:
    """The routing fields of a Chatwoot conversation (payload or API response)."""

    conversation_id: str
    contact_id: str | None = None
    phone: str | None = None
    inbox_id: str | None = None


@runtime_checkable
class ChatwootRefResolver(Protocol):
    """Translates between Chatwoot conversations and domain conversation refs."""

    def resolve(self, conversation: ChatwootConversation) -> ConversationRef:
        """Build the domain ref of a Chatwoot conversation."""
        ...

    def chatwoot_id(self, ref: ConversationRef) -> str:
        """Return the Chatwoot conversation id a domain ref addresses.

        Raises:
            LookupError: when the ref carries no Chatwoot conversation id.
        """
        ...


@dataclass(frozen=True, slots=True)
class DefaultRefResolver:
    """One Chatwoot account serving one channel, keyed by the customer phone.

    The customer id is the phone number (``contact phone`` first, then the Chatwoot
    contact id, then the conversation id) so a customer keeps one conversation when
    Chatwoot reopens or splits conversations.
    """

    channel_account_id: str
    channel: Channel = Channel.WHATSAPP

    def resolve(self, conversation: ChatwootConversation) -> ConversationRef:
        customer_id = conversation.phone or conversation.contact_id or conversation.conversation_id
        return ConversationRef(
            channel=self.channel,
            channel_account_id=self.channel_account_id,
            customer_id=customer_id,
            inbox_conversation_id=conversation.conversation_id,
        )

    def chatwoot_id(self, ref: ConversationRef) -> str:
        if ref.inbox_conversation_id:
            return ref.inbox_conversation_id
        raise LookupError(f"conversation {ref.key} has no Chatwoot conversation id")


__all__ = [
    "ChatwootConversation",
    "ChatwootRefResolver",
    "DefaultRefResolver",
]
