"""Tool stage: may this tool run, and does it need a person?

The rule is the existing one — the tool must exist, its argument schema must accept the
call, and ``config/permissions.yaml`` must allow it (``blocked`` beats
``approval_required`` beats ``auto``, anything unnamed is blocked). It is written here so
it is a guardrail like every other rule; :class:`agent_kit.agent.hooks.Hooks` calls
:meth:`ToolPermissions.verdict` from ``run_pre``, and the tool stage calls
:meth:`evaluate` to audit the same verdict.

Mapping: ``Allowed`` → ``permit``, ``NeedsApproval`` → ``handoff`` (a person approves
from the admin API), ``Blocked`` → ``block``.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from agent_kit.agent.permissions import (
    Allowed,
    Blocked,
    NeedsApproval,
    PermissionPolicy,
    PreVerdict,
)
from agent_kit.agent.tools import ToolRegistry
from agent_kit.guardrails.base import GuardrailDecision, block, handoff, permit
from agent_kit.guardrails.context import GuardrailContext

#: Name of the guardrail, also the ``guardrail`` key of its audit events.
TOOL_PERMISSIONS = "tool_permissions"

#: Reason recorded when a human must approve the call.
APPROVAL_NEEDED = "approval_required"

#: Reason recorded when the policy (or the schema) refuses the call.
TOOL_BLOCKED = "tool_blocked"


class ToolPermissions:
    """Tool stage: the PRE hook rule, expressed as a guardrail."""

    name = TOOL_PERMISSIONS

    def __init__(self, tools: ToolRegistry, policy: PermissionPolicy) -> None:
        self._tools = tools
        self._policy = policy

    def verdict(self, tool: str, args: Mapping[str, Any] | None = None) -> PreVerdict:
        """Validate the arguments and ask the policy, exactly as the PRE hook does."""
        spec = self._tools.get(tool)
        if spec is None:
            return Blocked(f"unknown tool: {tool}")
        problem = spec.validate(args or {})
        if problem is not None:
            return Blocked(f"invalid arguments for {tool}: {problem}")
        return self._policy.evaluate(tool, args or {})

    async def evaluate(self, context: GuardrailContext) -> GuardrailDecision:
        """Audit the verdict for the tool this turn is about to run."""
        tool = context.tool or ""
        verdict = self.verdict(tool, context.tool_args)
        if isinstance(verdict, Blocked):
            return block(self.name, verdict.reason, severity="warning")
        if isinstance(verdict, NeedsApproval):
            return handoff(self.name, f"{APPROVAL_NEEDED}: {verdict.reason}", severity="warning")
        if isinstance(verdict, Allowed):
            return permit(self.name, reason=verdict.reason)
        raise AssertionError(f"unexpected pre verdict: {verdict!r}")


__all__ = ["APPROVAL_NEEDED", "TOOL_BLOCKED", "TOOL_PERMISSIONS", "ToolPermissions"]
