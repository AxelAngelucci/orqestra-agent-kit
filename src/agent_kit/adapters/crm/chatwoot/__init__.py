"""Chatwoot contacts as a CRM: Chatwoot is deployed apart and reused as the CRM."""

from __future__ import annotations

from agent_kit.adapters.crm.chatwoot.crm import (
    NEXT_STEP_ATTRIBUTE,
    NEXT_STEP_DUE_ATTRIBUTE,
    STAGE_ATTRIBUTE,
    ChatwootCRM,
)

__all__ = [
    "NEXT_STEP_ATTRIBUTE",
    "NEXT_STEP_DUE_ATTRIBUTE",
    "STAGE_ATTRIBUTE",
    "ChatwootCRM",
]
