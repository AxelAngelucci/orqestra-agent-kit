"""The state every graph node reads and updates (S7).

``Estado`` is the LangGraph state schema. It is ``total=False`` so each node returns
only the keys it changes; the service seeds the full dict when a run starts.
"""

from __future__ import annotations

from typing import Any, TypedDict

from agent_kit.agent.skills import Skill
from agent_kit.domain import (
    BusinessProfile,
    Contact,
    ConversationRef,
    Decision,
    HandoffSummary,
    LeadQualification,
    Message,
    ToolCallRecord,
)


class Estado(TypedDict, total=False):
    """One conversation being processed by the agent loop."""

    conversation: ConversationRef
    messages: list[Message]
    decision: Decision | None
    qualification: LeadQualification | None
    contact: Contact | None
    business: BusinessProfile | None
    skills: list[Skill]
    tool_call: ToolCallRecord | None
    tool_result: dict[str, Any] | None
    verification: dict[str, Any] | None
    reply: str | None
    handoff: HandoffSummary | None
    iteration: int


__all__ = ["Estado"]
