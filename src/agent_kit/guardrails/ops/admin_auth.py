"""Ops: the admin API answers only to the bearer token of the deployment.

``ADMIN_API_TOKEN`` protects ``/admin/*`` (conversation audit, approvals). The rule lives
here and :mod:`agent_kit.gateway.app` calls :meth:`AdminAuthorization.check`, mapping the
decision onto HTTP: no token configured means the routes do not exist (``404``), a wrong
or missing token is ``401``. The comparison is constant-time and byte-based, so a
non-ASCII header is a rejection instead of a server error.
"""

from __future__ import annotations

import hmac

from pydantic import SecretStr

from agent_kit.guardrails.base import GuardrailDecision, block, permit

#: Name of the guardrail, also the ``guardrail`` key of its audit events.
ADMIN_AUTH = "admin_auth"

#: Reason recorded when no admin token is configured (the routes are hidden).
ADMIN_DISABLED = "admin_disabled"

#: Reason recorded for a missing or wrong bearer token.
ADMIN_TOKEN_INVALID = "admin_token_invalid"


class AdminAuthorization:
    """Ops: the bearer-token check of the admin API."""

    name = ADMIN_AUTH

    def __init__(self, token: SecretStr | str | None) -> None:
        self._token = token.get_secret_value() if isinstance(token, SecretStr) else token

    def check(self, authorization: str | None) -> GuardrailDecision:
        """Decide whether ``authorization`` may use the admin API."""
        if self._token is None:
            return block(self.name, ADMIN_DISABLED, severity="info")
        scheme, _, value = (authorization or "").partition(" ")
        # Compare bytes: ``compare_digest`` raises on non-ASCII ``str`` operands, and a
        # non-ASCII header must be a rejection, not a server error.
        expected = self._token.encode("utf-8")
        if scheme.lower() != "bearer" or not hmac.compare_digest(
            value.strip().encode("utf-8"), expected
        ):
            return block(self.name, ADMIN_TOKEN_INVALID, severity="warning")
        return permit(self.name, reason="admin_token")


__all__ = ["ADMIN_AUTH", "ADMIN_DISABLED", "ADMIN_TOKEN_INVALID", "AdminAuthorization"]
