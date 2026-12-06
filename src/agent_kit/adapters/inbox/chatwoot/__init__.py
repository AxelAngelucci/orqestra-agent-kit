"""Chatwoot adapters: REST client, signed webhooks, the inbox port and the WhatsApp channel.

Everything here talks to a Chatwoot installation deployed apart from the agent
(Chatwoot is never vendored into this project).
"""

from __future__ import annotations

from agent_kit.adapters.inbox.chatwoot.client import ChatwootAPIError, ChatwootClient
from agent_kit.adapters.inbox.chatwoot.gateway import ChatwootWhatsAppGateway
from agent_kit.adapters.inbox.chatwoot.inbox import ChatwootInbox
from agent_kit.adapters.inbox.chatwoot.refs import (
    ChatwootConversation,
    ChatwootRefResolver,
    DefaultRefResolver,
)
from agent_kit.adapters.inbox.chatwoot.webhook import (
    SIGNATURE_HEADER,
    TIMESTAMP_HEADER,
    ChatwootEvent,
    ChatwootEventKind,
    InvalidSignatureError,
    parse_event,
    verify_signature,
)

__all__ = [
    "SIGNATURE_HEADER",
    "TIMESTAMP_HEADER",
    "ChatwootAPIError",
    "ChatwootClient",
    "ChatwootConversation",
    "ChatwootEvent",
    "ChatwootEventKind",
    "ChatwootInbox",
    "ChatwootRefResolver",
    "ChatwootWhatsAppGateway",
    "DefaultRefResolver",
    "InvalidSignatureError",
    "parse_event",
    "verify_signature",
]
