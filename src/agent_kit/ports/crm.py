"""CRM port: contacts, pipeline stage, notes and next steps."""

from __future__ import annotations

from datetime import datetime
from typing import Protocol, runtime_checkable

from agent_kit.domain.contact import Contact


@runtime_checkable
class CRM(Protocol):
    """Customer relationship backend (memory, Chatwoot contacts, HubSpot...).

    Implementations raise ``LookupError`` when a contact id is unknown.
    """

    async def find_contact(self, phone_or_email: str) -> Contact | None:
        """Look a contact up by phone number or email; ``None`` when unknown."""
        ...

    async def upsert_contact(self, contact: Contact) -> Contact:
        """Create the contact when ``contact.id`` is ``None``, otherwise update it.

        Returns the stored contact, always with an id assigned.
        """
        ...

    async def set_stage(self, contact_id: str, stage: str) -> None:
        """Move the contact to a pipeline stage."""
        ...

    async def add_note(self, contact_id: str, text: str) -> None:
        """Append an internal note to the contact timeline."""
        ...

    async def set_next_step(self, contact_id: str, step: str, due: datetime | None = None) -> None:
        """Record the next action agreed with the customer and when it is due."""
        ...


__all__ = ["CRM"]
