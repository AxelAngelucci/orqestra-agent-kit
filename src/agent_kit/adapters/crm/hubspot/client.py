"""Thin async client for the HubSpot CRM v3 REST API.

Only the endpoints the ``CRM`` port needs are wrapped, so the adapter stays easy to
read and to mock:

* ``POST /crm/v3/objects/contacts/search`` -- filter-group search by any property;
* ``POST /crm/v3/objects/contacts`` -- create a contact from properties;
* ``PATCH /crm/v3/objects/contacts/{contactId}`` -- update contact properties;
* ``POST /crm/v3/objects/notes`` -- create a note object associated to a contact.

Authentication is a private-app access token sent as ``Authorization: Bearer``.
HubSpot answers ``404`` for unknown record ids, which this client maps to
``LookupError`` as the port requires.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import httpx

#: Public HubSpot API host.
BASE_URL = "https://api.hubapi.com"

#: Contact properties the adapter reads and writes.
CONTACT_PROPERTIES: tuple[str, ...] = (
    "firstname",
    "lastname",
    "phone",
    "email",
    "stage",
    "next_step",
    "next_step_due",
)

#: HubSpot-defined association type "note to contact" (see the CRM v3 associations API).
NOTE_TO_CONTACT_ASSOCIATION_TYPE_ID = 202


class HubSpotError(RuntimeError):
    """A HubSpot response the adapter cannot interpret."""


class HubSpotClient:
    """HTTP client for the subset of the HubSpot CRM v3 API used by the adapter."""

    def __init__(
        self,
        api_token: str,
        http: httpx.AsyncClient,
        *,
        base_url: str = BASE_URL,
    ) -> None:
        self._http = http
        self._base_url = base_url.rstrip("/")
        self._headers = {
            "Authorization": f"Bearer {api_token}",
            "Content-Type": "application/json",
        }

    async def search_contacts(
        self,
        *,
        property_name: str,
        value: str,
        limit: int = 1,
    ) -> list[dict[str, Any]]:
        """Return contacts whose ``property_name`` equals ``value`` (``EQ`` filter)."""
        payload = {
            "filterGroups": [
                {"filters": [{"propertyName": property_name, "operator": "EQ", "value": value}]}
            ],
            "properties": list(CONTACT_PROPERTIES),
            "limit": limit,
        }
        response = await self._http.post(
            self._url("/crm/v3/objects/contacts/search"),
            json=payload,
            headers=self._headers,
        )
        results = self._json(response).get("results") or []
        return [record for record in results if isinstance(record, dict)]

    async def create_contact(self, properties: dict[str, str]) -> dict[str, Any]:
        """Create a contact and return the stored record."""
        response = await self._http.post(
            self._url("/crm/v3/objects/contacts"),
            json={"properties": properties},
            headers=self._headers,
        )
        return self._json(response)

    async def update_contact(self, contact_id: str, properties: dict[str, str]) -> dict[str, Any]:
        """Update the given properties of an existing contact."""
        response = await self._http.patch(
            self._url(f"/crm/v3/objects/contacts/{contact_id}"),
            json={"properties": properties},
            headers=self._headers,
        )
        return self._json(response)

    async def create_note(
        self,
        contact_id: str,
        body: str,
        *,
        timestamp: datetime | None = None,
    ) -> dict[str, Any]:
        """Create a note engagement associated to ``contact_id``."""
        at = timestamp if timestamp is not None else datetime.now(UTC)
        payload = {
            "properties": {
                "hs_note_body": body,
                "hs_timestamp": str(int(at.timestamp() * 1000)),
            },
            "associations": [
                {
                    "to": {"id": contact_id},
                    "types": [
                        {
                            "associationCategory": "HUBSPOT_DEFINED",
                            "associationTypeId": NOTE_TO_CONTACT_ASSOCIATION_TYPE_ID,
                        }
                    ],
                }
            ],
        }
        response = await self._http.post(
            self._url("/crm/v3/objects/notes"),
            json=payload,
            headers=self._headers,
        )
        return self._json(response)

    def _url(self, path: str) -> str:
        return f"{self._base_url}{path}"

    @staticmethod
    def _json(response: httpx.Response) -> dict[str, Any]:
        if response.status_code == 404:
            raise LookupError(f"HubSpot object not found: {response.request.url}")
        response.raise_for_status()
        payload: Any = response.json()
        if not isinstance(payload, dict):
            raise HubSpotError(f"unexpected HubSpot response body: {payload!r}")
        return payload


__all__ = [
    "BASE_URL",
    "CONTACT_PROPERTIES",
    "NOTE_TO_CONTACT_ASSOCIATION_TYPE_ID",
    "HubSpotClient",
    "HubSpotError",
]
