"""Channels the agent can answer and the inbox statuses used for handoff."""

from __future__ import annotations

from enum import StrEnum


class Channel(StrEnum):
    """Customer-facing transport a conversation arrives on."""

    WHATSAPP = "whatsapp"
    EMAIL = "email"
    SMS = "sms"


class InboxStatus(StrEnum):
    """Chatwoot-like inbox state.

    ``PENDING`` means the bot owns the conversation; ``OPEN`` means a human took it
    over. Handoff is ``set_status(OPEN)`` + private note + labels; handing back to
    the bot is ``set_status(PENDING)``.
    """

    PENDING = "pending"
    OPEN = "open"


__all__ = ["Channel", "InboxStatus"]
