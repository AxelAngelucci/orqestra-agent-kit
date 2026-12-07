"""Service-account access tokens for the Google API adapters of the ERP port.

The flow is the same one the calendar adapter uses (and the same one documented for a
server-side agent): sign a JWT assertion with the service-account private key, exchange
it at the token endpoint for an access token, and reuse that token until shortly before
it expires. No OAuth consent screen and no Google client libraries are involved.

Adapters never import each other, so this module keeps the ERP package's own copy of the
four steps instead of reaching into ``adapters/calendar/google.py``. Only the Sheets
adapter uses it today.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import jwt

#: Token endpoint used when the service-account file does not declare ``token_uri``.
DEFAULT_TOKEN_URI = "https://oauth2.googleapis.com/token"

#: Lifetime of the signed assertion; Google rejects anything longer than one hour.
ASSERTION_LIFETIME = timedelta(minutes=55)


class ServiceAccountAuth:
    """Access tokens of one Google service account, for one OAuth scope.

    Args:
        credentials_file: JSON key downloaded from Google Cloud.
        scope: OAuth scope the token is requested for.
        http: client used for the token request (shared by the deployment).
        token_uri: endpoint override, for tests and for a proxy.
    """

    def __init__(
        self,
        credentials_file: str | Path,
        scope: str,
        http: httpx.AsyncClient,
        *,
        token_uri: str | None = None,
        assertion_lifetime: timedelta = ASSERTION_LIFETIME,
    ) -> None:
        account = read_service_account(credentials_file)
        self._client_email = account["client_email"]
        self._private_key = account["private_key"]
        self._token_uri = token_uri or account.get("token_uri") or DEFAULT_TOKEN_URI
        self._scope = scope
        self._http = http
        self._lifetime = assertion_lifetime
        self._access_token: str | None = None
        self._expires_at: datetime | None = None

    async def token(self) -> str:
        """A valid access token, requesting a new one only when the cached one expired."""
        now = datetime.now(UTC)
        if (
            self._access_token is not None
            and self._expires_at is not None
            and now < self._expires_at - timedelta(seconds=60)
        ):
            return self._access_token

        issued_at = int(now.timestamp())
        assertion = jwt.encode(
            {
                "iss": self._client_email,
                "scope": self._scope,
                "aud": self._token_uri,
                "iat": issued_at,
                "exp": int((now + self._lifetime).timestamp()),
            },
            self._private_key,
            algorithm="RS256",
        )
        response = await self._http.post(
            self._token_uri,
            data={
                "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                "assertion": assertion,
            },
        )
        response.raise_for_status()
        payload: Any = response.json()
        if not isinstance(payload, dict) or "access_token" not in payload:
            raise ValueError("Google token endpoint did not return an access_token")
        self._access_token = str(payload["access_token"])
        self._expires_at = now + timedelta(seconds=int(payload.get("expires_in", 3600)))
        return self._access_token


def read_service_account(path: str | Path) -> dict[str, str]:
    """Read the fields of a service-account JSON key.

    Raises:
        ValueError: when the file is not a JSON object or misses a required field.
    """
    account: Any = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(account, dict):
        raise ValueError(f"service account file {path} must contain a JSON object")
    try:
        return {
            "client_email": str(account["client_email"]),
            "private_key": str(account["private_key"]),
            "token_uri": str(account.get("token_uri") or DEFAULT_TOKEN_URI),
        }
    except KeyError as exc:
        raise ValueError(f"service account file {path} is missing {exc}") from None


__all__ = [
    "ASSERTION_LIFETIME",
    "DEFAULT_TOKEN_URI",
    "ServiceAccountAuth",
    "read_service_account",
]
