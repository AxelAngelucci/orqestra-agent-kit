"""Async client for the Chatwoot Platform API v1.

Only the endpoints the adapters need are wrapped: conversation messages, the
pending/open status toggle, labels, conversation listing and contact management.
The client owns an ``httpx.AsyncClient`` unless one is injected (tests inject a
respx-mocked client, deployments share one client per process).

Authentication sends both headers Chatwoot accepts: ``api_access_token`` (the
long-standing user/agent-bot token header) and ``Authorization: Bearer``
(Chatwoot ``v4.19.0`` and later). Every request is absolute, built from
``base_url``, so an injected client does not need a base URL of its own.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, cast

import httpx

from agent_kit.config import Settings
from agent_kit.domain.channel import InboxStatus

DEFAULT_TIMEOUT_SECONDS = 10.0


class ChatwootAPIError(RuntimeError):
    """A Chatwoot API call answered with a non-2xx status."""

    def __init__(self, *, method: str, path: str, status_code: int, body: str) -> None:
        self.method = method
        self.path = path
        self.status_code = status_code
        self.body = body
        super().__init__(f"{method} {path} failed with HTTP {status_code}: {body}")


class ChatwootClient:
    """Thin async wrapper over the Chatwoot Platform API v1.

    Args:
        base_url: Chatwoot installation root (``https://chatwoot.example.com``).
        api_token: user API token or agent-bot access token.
        account_id: numeric Chatwoot account id owning the inbox/contacts.
        http: optional shared ``httpx.AsyncClient``; when omitted the client
            creates and closes its own.
    """

    def __init__(
        self,
        base_url: str,
        api_token: str,
        account_id: int | str,
        *,
        http: httpx.AsyncClient | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._api_token = api_token
        self._account_id = str(account_id)
        self._http = http
        self._owns_http = http is None

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
        *,
        http: httpx.AsyncClient | None = None,
    ) -> ChatwootClient:
        """Build a client from ``Settings``.

        Raises:
            ValueError: when the Chatwoot base URL, account id or token is missing.
        """
        base_url = settings.chatwoot_base_url
        api_token = settings.chatwoot_api_token
        account_id = settings.chatwoot_account_id
        if not base_url or api_token is None or account_id is None:
            raise ValueError(
                "Chatwoot requires CHATWOOT_BASE_URL, CHATWOOT_ACCOUNT_ID and CHATWOOT_API_TOKEN"
            )
        return cls(base_url, api_token.get_secret_value(), account_id, http=http)

    @property
    def base_url(self) -> str:
        """Chatwoot installation root, without a trailing slash."""
        return self._base_url

    @property
    def account_id(self) -> str:
        """Chatwoot account id this client acts on."""
        return self._account_id

    def conversation_url(self, conversation_id: str | int) -> str:
        """Human-facing dashboard URL of a conversation (used in handoff notes)."""
        return f"{self._base_url}/app/accounts/{self._account_id}/conversations/{conversation_id}"

    async def aclose(self) -> None:
        """Close the HTTP client when this instance created it."""
        if self._owns_http and self._http is not None:
            await self._http.aclose()
            self._http = None

    # --- conversations ----------------------------------------------------

    async def create_message(
        self,
        conversation_id: str | int,
        content: str,
        *,
        private: bool = False,
    ) -> dict[str, Any]:
        """Post an outgoing message; ``private=True`` creates an internal note."""
        data = await self._request(
            "POST",
            self._conversation_path(conversation_id, "/messages"),
            json={"content": content, "message_type": "outgoing", "private": private},
        )
        return _as_dict(data)

    async def toggle_status(
        self,
        conversation_id: str | int,
        status: InboxStatus | str,
    ) -> dict[str, Any]:
        """Move the conversation between ``pending`` (bot) and ``open`` (human)."""
        data = await self._request(
            "POST",
            self._conversation_path(conversation_id, "/toggle_status"),
            json={"status": _status_value(status)},
        )
        return _as_dict(data)

    async def add_labels(
        self,
        conversation_id: str | int,
        labels: Sequence[str],
    ) -> dict[str, Any]:
        """Attach labels to a conversation."""
        data = await self._request(
            "POST",
            self._conversation_path(conversation_id, "/labels"),
            json={"labels": list(labels)},
        )
        return _as_dict(data)

    async def list_conversations(
        self,
        *,
        status: InboxStatus | str | None = None,
        inbox_id: int | str | None = None,
        page: int = 1,
    ) -> list[dict[str, Any]]:
        """List conversations of the account, one page at a time."""
        params: dict[str, str] = {"page": str(page)}
        if status is not None:
            params["status"] = _status_value(status)
        if inbox_id is not None:
            params["inbox_id"] = str(inbox_id)
        data = await self._request("GET", self._account_path("/conversations"), params=params)
        # ``{"data": {"meta": {...}, "payload": [...]}}`` on current Chatwoot versions,
        # ``{"payload": [...]}`` on older ones.
        body = _as_dict(data)
        container = _as_dict(body.get("data", body))
        return _as_dict_list(container.get("payload", []))

    # --- contacts ---------------------------------------------------------

    async def get_contact(self, contact_id: str | int) -> dict[str, Any]:
        """Fetch one contact by id."""
        return _contact(await self._request("GET", self._contact_path(contact_id)))

    async def search_contacts(self, query: str, *, page: int = 1) -> list[dict[str, Any]]:
        """Search contacts by phone, email or name."""
        data = await self._request(
            "GET",
            self._account_path("/contacts/search"),
            params={"q": query, "page": str(page)},
        )
        return [_contact(record) for record in _as_dict_list(_payload(data))]

    async def create_contact(
        self,
        *,
        name: str | None = None,
        phone_number: str | None = None,
        email: str | None = None,
        identifier: str | None = None,
        custom_attributes: dict[str, Any] | None = None,
        additional_attributes: dict[str, Any] | None = None,
        inbox_id: int | str | None = None,
    ) -> dict[str, Any]:
        """Create a contact and return it as Chatwoot serializes it."""
        body: dict[str, Any] = _without_none(
            {
                "name": name,
                "phone_number": phone_number,
                "email": email,
                "identifier": identifier,
                "custom_attributes": custom_attributes,
                "additional_attributes": additional_attributes,
                "inbox_id": inbox_id,
            }
        )
        return _contact(await self._request("POST", self._account_path("/contacts"), json=body))

    async def update_contact(
        self,
        contact_id: str | int,
        *,
        name: str | None = None,
        phone_number: str | None = None,
        email: str | None = None,
        custom_attributes: dict[str, Any] | None = None,
        additional_attributes: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Update the fields that are provided; ``None`` custom attributes clear them."""
        body: dict[str, Any] = _without_none(
            {
                "name": name,
                "phone_number": phone_number,
                "email": email,
                "custom_attributes": custom_attributes,
                "additional_attributes": additional_attributes,
            }
        )
        return _contact(await self._request("PUT", self._contact_path(contact_id), json=body))

    async def add_contact_note(self, contact_id: str | int, content: str) -> dict[str, Any]:
        """Append an internal note to the contact timeline."""
        data = await self._request(
            "POST",
            self._contact_path(contact_id, "/notes"),
            json={"content": content},
        )
        return _as_dict(data)

    # --- transport --------------------------------------------------------

    def _account_path(self, suffix: str) -> str:
        return f"/api/v1/accounts/{self._account_id}{suffix}"

    def _conversation_path(self, conversation_id: str | int, suffix: str) -> str:
        return self._account_path(f"/conversations/{conversation_id}{suffix}")

    def _contact_path(self, contact_id: str | int, suffix: str = "") -> str:
        return self._account_path(f"/contacts/{contact_id}{suffix}")

    def _headers(self) -> dict[str, str]:
        return {
            "api_access_token": self._api_token,
            "authorization": f"Bearer {self._api_token}",
            "content-type": "application/json",
            "accept": "application/json",
        }

    def _client(self) -> httpx.AsyncClient:
        if self._http is None:
            self._http = httpx.AsyncClient(timeout=DEFAULT_TIMEOUT_SECONDS)
            self._owns_http = True
        return self._http

    async def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        response = await self._client().request(
            method, f"{self._base_url}{path}", headers=self._headers(), **kwargs
        )
        if response.status_code >= 400:
            raise ChatwootAPIError(
                method=method,
                path=path,
                status_code=response.status_code,
                body=response.text[:500],
            )
        if not response.content:
            return {}
        try:
            return response.json()
        except ValueError:  # a 2xx answer that is not JSON carries no useful payload
            return {}


def _status_value(status: InboxStatus | str) -> str:
    return status.value if isinstance(status, InboxStatus) else str(status)


def _payload(value: Any) -> Any:
    """Unwrap Chatwoot's ``{"payload": ...}`` envelope when present."""
    if isinstance(value, dict):
        data = cast(dict[str, Any], value)
        return data.get("payload", data)
    return value


def _contact(value: Any) -> dict[str, Any]:
    """Extract a single contact from a Chatwoot response."""
    payload = _payload(value)
    data = _as_dict(payload)
    if isinstance(data.get("contact"), dict):
        return _as_dict(data["contact"])
    return data


def _as_dict(value: Any) -> dict[str, Any]:
    return dict(cast(dict[str, Any], value)) if isinstance(value, dict) else {}


def _as_dict_list(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [_as_dict(item) for item in value]


def _without_none(values: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in values.items() if value is not None}


__all__ = ["DEFAULT_TIMEOUT_SECONDS", "ChatwootAPIError", "ChatwootClient"]
