"""The agent loop decision: call a tool, answer, or hand off to a human."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, get_args

DecisionAction = Literal["use_tool", "respond", "handoff"]

VALID_ACTIONS: frozenset[str] = frozenset(get_args(DecisionAction))


@dataclass(frozen=True, slots=True)
class Decision:
    """Structured output of the ``decidir`` node.

    ``use_tool`` requires ``tool``; ``respond`` requires ``reply``; ``handoff`` may
    name the ``delegate`` that should take over. Anything else is rejected so a
    malformed LLM answer cannot silently skip the graph branches.
    """

    action: DecisionAction
    reasoning: str
    tool: str | None = None
    tool_args: dict[str, Any] | None = None
    reply: str | None = None
    delegate: str | None = None

    def __post_init__(self) -> None:
        if self.action not in VALID_ACTIONS:
            allowed = ", ".join(sorted(VALID_ACTIONS))
            raise ValueError(f"action must be one of {allowed}, got {self.action!r}")
        if self.action == "use_tool" and not self.tool:
            raise ValueError("action 'use_tool' requires a tool name")
        if self.action == "respond" and not self.reply:
            raise ValueError("action 'respond' requires a reply")


__all__ = ["VALID_ACTIONS", "Decision", "DecisionAction"]
