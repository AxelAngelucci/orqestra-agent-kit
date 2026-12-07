"""PRE and POST hooks around every tool call.

``run_pre`` is the gate: it validates the arguments against the tool schema and asks
the permission policy. A tool only runs when ``run_pre`` answers ``Allowed``.
``run_post`` turns the outcome into a :class:`ToolCallRecord` and audits it.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from agent_kit.agent.permissions import (
    Allowed,
    Blocked,
    NeedsApproval,
    PermissionPolicy,
    PreVerdict,
)
from agent_kit.agent.tools import ToolContext, ToolError, ToolRegistry
from agent_kit.domain import Approval, ConversationRef, ToolCallRecord, ToolStatus
from agent_kit.guardrails.tool.permissions import ToolPermissions
from agent_kit.observability.events import error_event, tool_call_event
from agent_kit.observability.recorder import AuditRecorder, current_recorder, peek_recorder


@dataclass(frozen=True, slots=True)
class Hooks:
    """The PRE/POST hook pair, wired to one registry, policy and recorder."""

    tools: ToolRegistry
    policy: PermissionPolicy
    recorder: AuditRecorder | None = None

    def _recorder(self) -> AuditRecorder:
        """The recorder of the running graph invocation, else the wired one."""
        return peek_recorder() or self.recorder or current_recorder()

    def run_pre(self, tool: str, args: Mapping[str, Any] | None = None) -> PreVerdict:
        """Validate ``args`` and check the permission policy for ``tool``.

        The rule lives in the tool-stage guardrail
        (:class:`agent_kit.guardrails.tool.permissions.ToolPermissions`); this hook is the
        caller, so the policy has one implementation.
        """
        return ToolPermissions(self.tools, self.policy).verdict(tool, args)

    async def run_post(
        self,
        tool: str,
        args: Mapping[str, Any] | None = None,
        result: Any = None,
        latency_ms: int = 0,
        *,
        conversation: ConversationRef | None = None,
        status: ToolStatus | None = None,
        error: str | None = None,
    ) -> ToolCallRecord:
        """Build, audit and return the record of a finished (or refused) tool call."""
        record = ToolCallRecord(
            tool=tool,
            args=dict(args or {}),
            result=result,
            status=_status(status, error),
            latency_ms=latency_ms,
            error=error,
        )
        if conversation is not None:
            await self._recorder().record(tool_call_event(conversation, record))
            if record.status is ToolStatus.ERROR:
                await self._recorder().record(
                    error_event(conversation, error or f"{tool} failed", where="tool")
                )
        return record

    async def execute(
        self,
        tool: str,
        args: Mapping[str, Any] | None = None,
        *,
        context: ToolContext | None = None,
        conversation: ConversationRef | None = None,
    ) -> ToolCallRecord:
        """Run ``tool`` only when the PRE hook allows it, then audit with the POST hook."""
        target = conversation or (context.conversation if context is not None else None)
        verdict: PreVerdict = self.run_pre(tool, args)
        if isinstance(verdict, NeedsApproval):
            return await self.run_post(
                tool,
                args,
                None,
                0,
                conversation=target,
                status=ToolStatus.NEEDS_APPROVAL,
                error=verdict.reason,
            )
        if isinstance(verdict, Blocked):
            return await self.run_post(
                tool,
                args,
                None,
                0,
                conversation=target,
                status=ToolStatus.BLOCKED,
                error=verdict.reason,
            )
        if not isinstance(verdict, Allowed):  # pragma: no cover - exhaustive union guard
            raise AssertionError(f"unexpected pre verdict: {verdict!r}")
        return await self._invoke(tool, dict(args or {}), context, target)

    async def execute_approved(
        self,
        tool: str,
        args: Mapping[str, Any] | None = None,
        *,
        approval: Approval,
        context: ToolContext | None = None,
        conversation: ConversationRef | None = None,
    ) -> ToolCallRecord:
        """Run a tool a human approved: only the threshold (approval) gate is skipped.

        The tool must still exist, its schema must accept ``args`` and the current
        policy must not block it. ``approval`` proves which call a human reviewed.

        Raises:
            ValueError: when ``approval`` was issued for a different tool or arguments.
        """
        target = conversation or (context.conversation if context is not None else None)
        call_args = dict(args or {})
        if approval.tool != tool or dict(approval.args) != call_args:
            raise ValueError(
                f"approval {approval.id} covers {approval.tool} {dict(approval.args)}, "
                f"not {tool} {call_args}"
            )
        verdict: PreVerdict = self.run_pre(tool, call_args)
        if isinstance(verdict, Blocked):
            return await self.run_post(
                tool,
                call_args,
                None,
                0,
                conversation=target,
                status=ToolStatus.BLOCKED,
                error=verdict.reason,
            )
        return await self._invoke(tool, call_args, context, target)

    async def _invoke(
        self,
        tool: str,
        args: Mapping[str, Any],
        context: ToolContext | None,
        conversation: ConversationRef | None,
    ) -> ToolCallRecord:
        """Run a validated tool call and audit it with the POST hook."""
        started = time.perf_counter()
        try:
            result = await self.tools.run(tool, args, context=context)
        except ToolError as exc:
            return await self.run_post(
                tool, args, None, _elapsed_ms(started), conversation=conversation, error=str(exc)
            )
        except Exception as exc:
            return await self.run_post(
                tool,
                args,
                None,
                _elapsed_ms(started),
                conversation=conversation,
                error=f"{tool} failed: {exc}",
            )
        return await self.run_post(
            tool, args, result, _elapsed_ms(started), conversation=conversation
        )


def _status(status: ToolStatus | None, error: str | None) -> ToolStatus:
    if status is not None:
        return status
    return ToolStatus.ERROR if error is not None else ToolStatus.OK


def _elapsed_ms(started: float) -> int:
    return int((time.perf_counter() - started) * 1000)


__all__ = ["Hooks"]
