"""Chatwoot contacts as the ``CRM`` port.

Chatwoot is a business integration here, not just an inbox: its contacts carry the
phone/email identity the agent already uses, and contact custom attributes hold the
pipeline ``stage`` and the agreed ``next_step``/``next_step_due``. Notes go to the
contact timeline, so a human sees what the agent promised.

The adapter depends on the contacts slice of the Chatwoot API through
:class:`ChatwootContactsAPI` (structural typing), so it never imports another
adapter package; the deployment injects the shared Chatwoot REST client.

Custom attributes must exist in Chatwoot's contact attribute definitions; a
deployment creates ``stage``, ``next_step`` and ``next_step_due`` as text/date
attributes. Sending ``None`` for an attribute clears it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, NoReturn, Protocol, runtime_checkable

from agent_kit.domain.contact import Contact

STAGE_ATTRIBUTE = "stage"
NEXT_STEP_ATTRIBUTE = "next_step"
NEXT_STEP_DUE_ATTRIBUTE = "next_step_due"

#: Custom attributes owned by the agent and projected onto ``Contact.stage``/``attributes``.
AGENT_ATTRIBUTES = frozenset({STAGE_ATTRIBUTE, NEXT_STEP_ATTRIBUTE, NEXT_STEP_DUE_ATTRIBUTE})

DEFAULT_STAGE = "new"


@runtime_checkable
class ChatwootContactsAPI(Protocol):
    """Contacts slice of the Chatwoot Platform API used by the CRM.

    Implementations raise a ``RuntimeError`` subclass carrying a ``status_code``
    attribute on API failures (``404`` means "unknown contact").
    """

    async def search_contacts(self, query: str, *, page: int = 1) -> list[dict[str, Any]]:
        """Search contacts by phone, email or name."""
        ...

    async def create_contact(
        self,
        *,
        name: str | None = None,
        phone_number: str | None = None,
        email: str | None = None,
        custom_attributes: dict[str, Any] | None = None,
        inbox_id: int | str | None = None,
    ) -> dict[str, Any]:
        """Create a contact and return the serialized record."""
        ...

    async def update_contact(
        self,
        contact_id: str | int,
        *,
        name: str | None = None,
        phone_number: str | None = None,
        email: str | None = None,
        custom_attributes: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Update the provided fields; ``None`` custom attributes clear them."""
        ...

    async def add_contact_note(self, contact_id: str | int, content: str) -> dict[str, Any]:
        """Append an internal note to the contact timeline."""
        ...


@dataclass(frozen=True, slots=True)
class ChatwootCRM:
    """CRM over Chatwoot contacts.

    Args:
        client: Chatwoot contacts API (the shared REST client in a deployment).
        inbox_id: inbox new contacts are attached to (Chatwoot requires one to start
            a conversation); optional, contacts are still created without it.
    """

    client: ChatwootContactsAPI
    inbox_id: int | str | None = None

    async def find_contact(self, phone_or_email: str) -> Contact | None:
        """Look a contact up by phone number or email; ``None`` when unknown."""
        needle = phone_or_email.strip()
        if not needle:
            return None
        for record in await self.client.search_contacts(needle):
            contact = _to_contact(record)
            if contact is not None and _matches(contact, needle):
                return contact
        return None

    async def upsert_contact(self, contact: Contact) -> Contact:
        """Create the contact when it has no id, otherwise update it in place."""
        contact_id = contact.id
        if contact_id is None:
            existing = await self.find_contact(contact.phone or contact.email or "")
            contact_id = existing.id if existing is not None else None

        if contact_id is None:
            record = await self.client.create_contact(
                name=contact.name,
                phone_number=contact.phone,
                email=contact.email,
                custom_attributes=self._attributes(contact),
                inbox_id=self.inbox_id,
            )
        else:
            record = await self.client.update_contact(
                contact_id,
                name=contact.name,
                phone_number=contact.phone,
                email=contact.email,
                custom_attributes=self._attributes(contact),
            )
        stored = _to_contact(record)
        if stored is None:
            raise ValueError(f"chatwoot returned an unusable contact record for {contact.name!r}")
        return stored

    async def set_stage(self, contact_id: str, stage: str) -> None:
        """Move the contact to a pipeline stage (``stage`` custom attribute)."""
        await self._update_attributes(contact_id, {STAGE_ATTRIBUTE: stage})

    async def add_note(self, contact_id: str, text: str) -> None:
        """Append an internal note to the contact timeline."""
        try:
            await self.client.add_contact_note(contact_id, text)
        except RuntimeError as error:
            _raise_lookup_error(error, contact_id)

    async def set_next_step(self, contact_id: str, step: str, due: datetime | None = None) -> None:
        """Record the next action and, when given, when it is due."""
        attributes: dict[str, Any] = {NEXT_STEP_ATTRIBUTE: step}
        attributes[NEXT_STEP_DUE_ATTRIBUTE] = None if due is None else due.isoformat()
        await self._update_attributes(contact_id, attributes)

    async def _update_attributes(self, contact_id: str, attributes: dict[str, Any]) -> None:
        try:
            await self.client.update_contact(contact_id, custom_attributes=attributes)
        except RuntimeError as error:
            _raise_lookup_error(error, contact_id)

    def _attributes(self, contact: Contact) -> dict[str, Any]:
        """Custom attributes to write for ``contact`` (its extras plus the stage)."""
        attributes: dict[str, Any] = dict(contact.attributes)
        attributes[STAGE_ATTRIBUTE] = contact.stage
        return attributes


def _to_contact(record: dict[str, Any]) -> Contact | None:
    """Project a Chatwoot contact onto the domain ``Contact``."""
    contact_id = _string(record.get("id"))
    phone = _string(record.get("phone_number"))
    email = _string(record.get("email"))
    if contact_id is None or (phone is None and email is None):
        return None
    custom = {
        key: value
        for key, value in _as_dict(record.get("custom_attributes")).items()
        if value is not None
    }
    return Contact(
        name=_string(record.get("name")) or phone or email or contact_id,
        id=contact_id,
        phone=phone,
        email=email,
        stage=_string(custom.get(STAGE_ATTRIBUTE)) or DEFAULT_STAGE,
        labels=[str(label) for label in _as_list(record.get("label_list"))],
        attributes={key: value for key, value in custom.items() if key not in AGENT_ATTRIBUTES},
    )


def _matches(contact: Contact, needle: str) -> bool:
    """Whether ``needle`` identifies ``contact`` (phone digits or email)."""
    digits = _digits(needle)
    if contact.phone is not None and digits and _digits(contact.phone) == digits:
        return True
    return bool(
        contact.email is not None
        and "@" in needle
        and contact.email.casefold() == needle.casefold()
    )


def _digits(value: str) -> str:
    return "".join(character for character in value if character.isdigit())


def _raise_lookup_error(error: RuntimeError, contact_id: str) -> NoReturn:
    if getattr(error, "status_code", None) == 404:
        raise LookupError(f"unknown Chatwoot contact: {contact_id}") from error
    raise error


def _string(value: object) -> str | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int | float):
        return str(value)
    if isinstance(value, str):
        text = value.strip()
        return text or None
    return None


def _as_dict(value: object) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def _as_list(value: object) -> list[object]:
    return list(value) if isinstance(value, list) else []


__all__ = [
    "AGENT_ATTRIBUTES",
    "DEFAULT_STAGE",
    "NEXT_STEP_ATTRIBUTE",
    "NEXT_STEP_DUE_ATTRIBUTE",
    "STAGE_ATTRIBUTE",
    "ChatwootCRM",
    "ChatwootContactsAPI",
]
