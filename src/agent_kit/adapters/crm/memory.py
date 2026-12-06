"""In-memory CRM adapter.

It is the default adapter of the boilerplate: no credentials, no external service,
state lost on restart. It keeps contacts, their note timeline and the next agreed
step in dictionaries, which makes it useful for demos and for the conformance
suite.
"""

from __future__ import annotations

import dataclasses
from datetime import datetime

from agent_kit.domain.contact import Contact


class MemoryCRM:
    """Dictionary-backed ``CRM``.

    ``contacts``, ``notes`` and ``next_steps`` are public on purpose: the admin
    views and the tests inspect the stored state without a second port.
    """

    def __init__(self) -> None:
        self.contacts: dict[str, Contact] = {}
        self.notes: dict[str, list[str]] = {}
        self.next_steps: dict[str, tuple[str, datetime | None]] = {}
        self._sequence = 0

    async def find_contact(self, phone_or_email: str) -> Contact | None:
        """Look a contact up by phone or email, ignoring case and padding."""
        needle = phone_or_email.strip().casefold()
        if not needle:
            return None
        for contact in self.contacts.values():
            if contact.phone and contact.phone.strip().casefold() == needle:
                return contact
            if contact.email and contact.email.strip().casefold() == needle:
                return contact
        return None

    async def upsert_contact(self, contact: Contact) -> Contact:
        """Create the contact when it has no id, otherwise update it.

        The pipeline stage is owned by ``set_stage``: updating a contact keeps the
        stored stage so a re-sync cannot silently move the customer backwards.
        """
        existing = self.contacts.get(contact.id) if contact.id is not None else None
        contact_id = contact.id
        if contact_id is None:
            self._sequence += 1
            contact_id = f"contact-{self._sequence}"
        stored = dataclasses.replace(
            contact,
            id=contact_id,
            stage=existing.stage if existing is not None else contact.stage,
            labels=list(contact.labels),
            attributes=dict(contact.attributes),
        )
        self.contacts[contact_id] = stored
        return stored

    async def set_stage(self, contact_id: str, stage: str) -> None:
        """Move the contact to ``stage`` in the pipeline."""
        contact = self._require(contact_id)
        self.contacts[contact_id] = dataclasses.replace(contact, stage=stage)

    async def add_note(self, contact_id: str, text: str) -> None:
        """Append ``text`` to the contact timeline."""
        self._require(contact_id)
        self.notes.setdefault(contact_id, []).append(text)

    async def set_next_step(self, contact_id: str, step: str, due: datetime | None = None) -> None:
        """Record the next agreed step, replacing the previous one."""
        self._require(contact_id)
        self.next_steps[contact_id] = (step, due)

    def _require(self, contact_id: str) -> Contact:
        try:
            return self.contacts[contact_id]
        except KeyError:
            raise LookupError(f"unknown contact: {contact_id}") from None


__all__ = ["MemoryCRM"]
