"""PRE/POST hooks: the permission hook must guard tool execution."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from tests.contract.support import MemoryAuditLog
from tests.unit.agent.support import make_ports, ref

from agent_kit.agent.hooks import Hooks
from agent_kit.agent.permissions import Allowed, Blocked, NeedsApproval, PermissionPolicy
from agent_kit.agent.tools import ToolContext, ToolRegistry, ToolSpec, build_tool_registry
from agent_kit.domain import Approval, ApprovalStatus, AuditEventType, ToolStatus
from agent_kit.observability.recorder import AuditRecorder

NOW = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)

POLICY = PermissionPolicy(
    auto=("crm_*", "erp_stock", "kb_search"),
    approval_required={"erp_create_quote": {"total": 5000}},
    blocked=("docs__delete_*",),
)


class Spy:
    """Records the arguments a tool was actually invoked with."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.failure: Exception | None = None

    async def __call__(self, context: ToolContext, args: Any) -> dict[str, Any]:
        self.calls.append(dict(args or {}))
        if self.failure is not None:
            raise self.failure
        return {"ok": True}


def build_hooks(registry: ToolRegistry | None = None, audit: MemoryAuditLog | None = None) -> Hooks:
    return Hooks(
        tools=registry or build_tool_registry(make_ports()),
        policy=POLICY,
        recorder=AuditRecorder(audit or MemoryAuditLog()),
    )


def spy_registry(spy: Spy, *, name: str = "erp_stock") -> ToolRegistry:
    return ToolRegistry([ToolSpec(name=name, description="spy", args_schema=None, runner=spy)])


def test_auto_tool_passes_the_pre_hook() -> None:
    hooks = build_hooks()

    verdict = hooks.run_pre("kb_search", {"query": "garantia"})

    assert isinstance(verdict, Allowed)


def test_unknown_tool_is_blocked_by_default() -> None:
    hooks = build_hooks()

    verdict = hooks.run_pre("shell_exec", {"cmd": "ls"})

    assert isinstance(verdict, Blocked)
    assert "shell_exec" in verdict.reason


def test_invalid_arguments_are_blocked_before_execution() -> None:
    hooks = build_hooks()

    verdict = hooks.run_pre("erp_stock", {})

    assert isinstance(verdict, Blocked)
    assert "product" in verdict.reason


def test_threshold_exceeded_needs_approval() -> None:
    hooks = build_hooks()

    verdict = hooks.run_pre(
        "erp_create_quote", {"product": "sedan", "quantity": 1, "customer_id": "c1", "total": 9000}
    )

    assert isinstance(verdict, NeedsApproval)
    assert "total" in verdict.reason


async def test_post_hook_emits_a_tool_call_event_with_latency() -> None:
    audit = MemoryAuditLog()
    hooks = build_hooks(audit=audit)

    record = await hooks.run_post(
        "erp_stock",
        {"product": "camioneta"},
        {"product": "camioneta", "quantity": 2, "available": True},
        37,
        conversation=ref(),
    )

    assert record.status is ToolStatus.OK
    assert record.latency_ms == 37
    assert record.result["quantity"] == 2
    assert [event.type for event in audit.events] == [AuditEventType.TOOL_CALL]
    assert audit.events[0].data["tool"] == "erp_stock"
    assert audit.events[0].duration_ms == 37


async def test_post_hook_records_and_audits_errors() -> None:
    audit = MemoryAuditLog()
    hooks = build_hooks(audit=audit)

    record = await hooks.run_post(
        "erp_stock", {"product": "tractor"}, None, 5, conversation=ref(), error="unknown product"
    )

    assert record.status is ToolStatus.ERROR
    assert record.error == "unknown product"
    types = [event.type for event in audit.events]
    assert types == [AuditEventType.TOOL_CALL, AuditEventType.ERROR]


async def test_post_hook_records_a_blocked_status_without_an_error_event() -> None:
    audit = MemoryAuditLog()
    hooks = build_hooks(audit=audit)

    record = await hooks.run_post(
        "shell_exec",
        {},
        None,
        0,
        conversation=ref(),
        status=ToolStatus.BLOCKED,
        error="tool not permitted by policy: shell_exec",
    )

    assert record.status is ToolStatus.BLOCKED
    assert [event.type for event in audit.events] == [AuditEventType.TOOL_CALL]


async def test_execute_runs_an_allowed_tool_and_records_it() -> None:
    spy = Spy()
    hooks = build_hooks(spy_registry(spy))

    record = await hooks.execute("erp_stock", {"product": "camioneta"}, conversation=ref())

    assert record.status is ToolStatus.OK
    assert record.result == {"ok": True}
    assert spy.calls == [{"product": "camioneta"}]


async def test_execute_never_runs_a_tool_that_needs_approval() -> None:
    spy = Spy()
    registry = spy_registry(spy, name="erp_create_quote")
    hooks = build_hooks(registry)

    record = await hooks.execute(
        "erp_create_quote",
        {"product": "sedan", "quantity": 1, "customer_id": "c1", "total": 9000},
        conversation=ref(),
    )

    assert record.status is ToolStatus.NEEDS_APPROVAL
    assert spy.calls == []
    assert record.error is not None


async def test_execute_never_runs_a_blocked_tool() -> None:
    spy = Spy()
    hooks = build_hooks(spy_registry(spy, name="shell_exec"))

    record = await hooks.execute("shell_exec", {"cmd": "ls"}, conversation=ref())

    assert record.status is ToolStatus.BLOCKED
    assert spy.calls == []


async def test_execute_turns_a_tool_failure_into_an_error_record() -> None:
    spy = Spy()
    spy.failure = RuntimeError("erp exploded")
    hooks = build_hooks(spy_registry(spy))

    record = await hooks.execute("erp_stock", {"product": "camioneta"}, conversation=ref())

    assert record.status is ToolStatus.ERROR
    assert record.error == "erp_stock failed: erp exploded"
    assert record.latency_ms >= 0


async def test_execute_passes_the_conversation_to_the_tool() -> None:
    seen: list[ToolContext] = []

    async def runner(context: ToolContext, args: Any) -> dict[str, Any]:
        seen.append(context)
        return {"ok": True}

    registry = ToolRegistry(
        [ToolSpec(name="kb_search", description="", args_schema=None, runner=runner)]
    )
    hooks = build_hooks(registry)

    await hooks.execute("kb_search", {}, context=ToolContext(conversation=ref()))

    assert seen and seen[0].conversation == ref()


@pytest.mark.parametrize("tool", ["crm_add_note", "kb_search", "erp_stock"])
def test_every_auto_tool_passes_pre_with_valid_arguments(tool: str) -> None:
    hooks = build_hooks()
    args = {
        "crm_add_note": {"contact_id": "contact-1", "text": "nota"},
        "kb_search": {"query": "garantia"},
        "erp_stock": {"product": "camioneta"},
    }[tool]

    assert isinstance(hooks.run_pre(tool, args), Allowed)


async def test_tool_not_mentioned_in_the_policy_is_never_executed_by_mcp_names() -> None:
    spy = Spy()
    hooks = build_hooks(spy_registry(spy, name="docs__delete_page"))

    record = await hooks.execute("docs__delete_page", {}, conversation=ref())

    assert record.status is ToolStatus.BLOCKED
    assert spy.calls == []


def approval_for(tool: str, args: dict[str, Any] | None = None) -> Approval:
    return Approval(
        id="approval-1",
        conversation=ref(),
        tool=tool,
        args=dict(args or {}),
        status=ApprovalStatus.APPROVED,
        decided_by="supervisor",
    )


async def test_execute_approved_skips_the_threshold_gate_but_still_audits() -> None:
    spy = Spy()
    audit = MemoryAuditLog()
    hooks = build_hooks(spy_registry(spy, name="erp_create_quote"), audit=audit)

    record = await hooks.execute_approved(
        "erp_create_quote",
        {"total": 9000},
        approval=approval_for("erp_create_quote", {"total": 9000}),
        conversation=ref(),
    )

    assert record.status is ToolStatus.OK
    assert spy.calls == [{"total": 9000}]
    assert [event.type for event in audit.events] == [AuditEventType.TOOL_CALL]


async def test_execute_approved_refuses_a_tool_the_policy_blocks() -> None:
    spy = Spy()
    hooks = build_hooks(spy_registry(spy, name="docs__delete_page"))

    record = await hooks.execute_approved(
        "docs__delete_page",
        {},
        approval=approval_for("docs__delete_page"),
        conversation=ref(),
    )

    assert record.status is ToolStatus.BLOCKED
    assert spy.calls == []
    assert record.error is not None


async def test_execute_approved_still_validates_the_tool_schema() -> None:
    hooks = build_hooks()

    record = await hooks.execute_approved(
        "erp_stock", {}, approval=approval_for("erp_stock"), conversation=ref()
    )

    assert record.status is ToolStatus.BLOCKED
    assert record.error is not None and "product" in record.error


async def test_execute_approved_rejects_an_approval_for_another_call() -> None:
    spy = Spy()
    hooks = build_hooks(spy_registry(spy))

    with pytest.raises(ValueError, match="approval"):
        await hooks.execute_approved(
            "erp_stock",
            {"product": "camioneta"},
            approval=approval_for("erp_create_quote", {"total": 9000}),
            conversation=ref(),
        )

    assert spy.calls == []
