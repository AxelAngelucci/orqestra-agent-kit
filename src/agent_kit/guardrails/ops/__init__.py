"""Ops guardrails: the rules of the operator surfaces (admin API today).

They are not part of the four message stages: :class:`AdminAuthorization` guards the
``/admin/*`` routes, and wave 2 adds dead-letter/alert/health rules here.
"""

from __future__ import annotations

from agent_kit.guardrails.ops.admin_auth import (
    ADMIN_AUTH,
    ADMIN_DISABLED,
    ADMIN_TOKEN_INVALID,
    AdminAuthorization,
)

__all__ = [
    "ADMIN_AUTH",
    "ADMIN_DISABLED",
    "ADMIN_TOKEN_INVALID",
    "AdminAuthorization",
]
