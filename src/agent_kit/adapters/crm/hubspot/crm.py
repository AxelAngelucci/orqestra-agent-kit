"""HubSpot implementation of the ``CRM`` port.

Mapping between the domain and HubSpot:

* ``Contact.name`` becomes ``firstname``/``lastname``;
* ``phone`` and ``email`` are the lookup properties;
* ``stage``, ``next_step`` and ``next_step_due`` are contact properties (create a
  custom property with those names in HubSpot, or point the constants in
  ``agent_kit.adapters.crm.hubspot.client`` at your own property names);
* notes are created as note engagements associated to the contact.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import httpx

from agent_kit.adapters.crm.hubspot.client import BASE_URL, HubSpotClient, HubSpotError
from agent_kit.domain.contact import Contact


class HubSpotCRM:
    """``CRM`` port over the HubSpot CRM v3 REST API."""

    def __init__(
        self,
        api_token: str,
        http: httpx.AsyncClient,
        *,
        base_url: str | None = None,
    ) -> None:
        self._client = HubSpotClient(api_token, http, base_url=base_url or BASE_URL)

    async def find_contact(self, phone_or_email: str) -> Contact | None:
        """Find a contact by email (when the value contains ``@``) or by phone."""
        value = phone_or_email.strip()
        if not value:
            return None
        property_name = "email" if "@" in value else "phone"
        records = await self._client.search_contacts(property_name=property_name, value=value)
        if not records:
            return None
        return self._to_contact(records[0])

    async def upsert_contact(self, contact: Contact) -> Contact:
        """Create the contact when it has no id, otherwise update its identity fields.

        On create the pipeline stage is written as given; on update only
        ``firstname``/``lastname``/``phone``/``email`` are touched, because
        ``stage`` and the next step are owned by ``set_stage``/``set_next_step`` and
        a re-sync must not reset the qualification the agent already made.
        """
        if contact.id is None:
            properties = self._identity_properties(contact) | {"stage": contact.stage}
            record = await self._client.create_contact(properties)
        else:
            record = await self._client.update_contact(
                contact.id, self._identity_properties(contact)
            )
        return self._to_contact(record)

    async def set_stage(self, contact_id: str, stage: str) -> None:
        """Write the ``stage`` contact property."""
        await self._client.update_contact(contact_id, {"stage": stage})

    async def add_note(self, contact_id: str, text: str) -> None:
        """Create a note engagement associated to the contact."""
        await self._client.create_note(contact_id, text, timestamp=datetime.now(UTC))

    async def set_next_step(self, contact_id: str, step: str, due: datetime | None = None) -> None:
        """Write the ``next_step`` and ``next_step_due`` contact properties."""
        properties = {"next_step": step, "next_step_due": due.isoformat() if due else ""}
        await self._client.update_contact(contact_id, properties)

    @staticmethod
    def _identity_properties(contact: Contact) -> dict[str, str]:
        firstname, lastname = _split_name(contact.name)
        properties = {"firstname": firstname, "lastname": lastname}
        if contact.phone:
            properties["phone"] = contact.phone
        if contact.email:
            properties["email"] = contact.email
        return properties

    @staticmethod
    def _to_contact(record: dict[str, Any]) -> Contact:
        contact_id = record.get("id")
        if not contact_id:
            raise HubSpotError(f"HubSpot contact record without id: {record!r}")
        properties: dict[str, Any] = record.get("properties") or {}
        firstname = str(properties.get("firstname") or "").strip()
        lastname = str(properties.get("lastname") or "").strip()
        name = " ".join(part for part in (firstname, lastname) if part)
        phone = _optional_text(properties.get("phone"))
        email = _optional_text(properties.get("email"))
        if not name:
            name = email or phone or str(contact_id)
        return Contact(
            id=str(contact_id),
            name=name,
            phone=phone,
            email=email,
            stage=str(properties.get("stage") or "new"),
        )


def _split_name(name: str) -> tuple[str, str]:
    """Split a display name into HubSpot's first/last name properties."""
    first, _, rest = name.strip().partition(" ")
    return first, rest.strip()


def _optional_text(value: Any) -> str | None:
    text = str(value).strip() if value is not None else ""
    return text or None


__all__ = ["HubSpotCRM"]
