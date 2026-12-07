"""The tool-stage permission guardrail and the ops guardrail of the admin API."""

from __future__ import annotations

from typing import Any

from tests.unit.agent.support import make_ports
from tests.unit.guardrails.support import context

from agent_kit.agent.hooks import Hooks
from agent_kit.agent.permissions import Allowed, Blocked, NeedsApproval, PermissionPolicy
from agent_kit.agent.tools import build_tool_registry
from agent_kit.config import Settings
from agent_kit.guardrails.ops.admin_auth import (
    ADMIN_DISABLED,
    ADMIN_TOKEN_INVALID,
    AdminAuthorization,
)
from agent_kit.guardrails.tool.permissions import ToolPermissions

POLICY = PermissionPolicy(
    auto=("crm_*", "erp_stock", "erp_create_quote"),
    approval_required={"erp_create_quote": {"total": 5000}},
    blocked=("kb_*",),
)


#: The arguments ``erp_create_quote`` requires (the threshold is read from ``total``).
QUOTE_ARGS: dict[str, Any] = {"product": "camioneta", "customer_id": "c-1", "total": 9000}


def registry() -> Any:
    return build_tool_registry(make_ports(), settings=Settings())


class TestToolPermissions:
    def test_an_allowed_tool_is_allowed(self) -> None:
        guard = ToolPermissions(registry(), POLICY)

        assert isinstance(guard.verdict("erp_stock", {"product": "camioneta"}), Allowed)

    def test_an_unknown_tool_is_blocked(self) -> None:
        guard = ToolPermissions(registry(), POLICY)

        assert isinstance(guard.verdict("nope", {}), Blocked)
        assert str(guard.verdict("nope", {}).reason) == "unknown tool: nope"

    def test_invalid_arguments_are_blocked(self) -> None:
        guard = ToolPermissions(registry(), POLICY)

        verdict = guard.verdict("erp_stock", {"wrong": 1})

        assert isinstance(verdict, Blocked)
        assert verdict.reason.startswith("invalid arguments for erp_stock")

    def test_a_blocked_pattern_is_blocked(self) -> None:
        guard = ToolPermissions(registry(), POLICY)

        assert isinstance(guard.verdict("kb_search", {"query": "garantía"}), Blocked)

    def test_a_threshold_over_the_limit_needs_approval(self) -> None:
        guard = ToolPermissions(registry(), POLICY)

        assert isinstance(
            guard.verdict("erp_create_quote", {**QUOTE_ARGS, "quantity": 1}), NeedsApproval
        )

    def test_a_threshold_under_the_limit_is_allowed(self) -> None:
        guard = ToolPermissions(registry(), POLICY)

        assert isinstance(
            guard.verdict("erp_create_quote", {**QUOTE_ARGS, "total": 10, "quantity": 1}), Allowed
        )

    def test_the_hooks_call_the_same_rule(self) -> None:
        tools = registry()
        hooks = Hooks(tools=tools, policy=POLICY)
        guard = ToolPermissions(tools, POLICY)

        for tool in ("erp_stock", "nope", "erp_delete_order"):
            assert hooks.run_pre(tool, {}) == guard.verdict(tool, {})


class TestToolPermissionsStage:
    async def test_an_allowed_call_is_audited_as_a_permit(self) -> None:
        guard = ToolPermissions(registry(), POLICY)

        decision = await guard.evaluate(
            context(text=None, tool="erp_stock", tool_args={"product": "camioneta"})
        )

        assert decision.action == "permit"
        assert decision.guardrail == "tool_permissions"

    async def test_a_blocked_call_is_audited_with_the_policy_reason(self) -> None:
        guard = ToolPermissions(registry(), POLICY)

        decision = await guard.evaluate(
            context(text=None, tool="kb_search", tool_args={"query": "garantía"})
        )

        assert decision.action == "block"
        assert decision.reason == "tool is blocked by policy: kb_search"

    async def test_a_call_over_the_threshold_is_audited_as_a_handoff(self) -> None:
        guard = ToolPermissions(registry(), POLICY)

        decision = await guard.evaluate(
            context(text=None, tool="erp_create_quote", tool_args={**QUOTE_ARGS, "quantity": 1})
        )

        assert decision.action == "handoff"
        assert decision.reason.startswith("approval_required: ")


class TestAdminAuthorization:
    def test_without_a_configured_token_the_routes_are_hidden(self) -> None:
        decision = AdminAuthorization(None).check("Bearer whatever")

        assert decision.action == "block"
        assert decision.reason == ADMIN_DISABLED
        assert decision.severity == "info"

    def test_a_missing_header_is_rejected(self) -> None:
        decision = AdminAuthorization("secret").check(None)

        assert decision.action == "block"
        assert decision.reason == ADMIN_TOKEN_INVALID

    def test_a_wrong_scheme_is_rejected(self) -> None:
        decision = AdminAuthorization("secret").check("Basic secret")

        assert decision.action == "block"

    def test_a_wrong_token_is_rejected(self) -> None:
        decision = AdminAuthorization("secret").check("Bearer nope")

        assert decision.action == "block"

    def test_a_non_ascii_header_is_a_rejection_not_an_exception(self) -> None:
        decision = AdminAuthorization("secret").check("Bearer ünicode")

        assert decision.action == "block"
        assert decision.reason == ADMIN_TOKEN_INVALID

    def test_the_right_token_is_permitted(self) -> None:
        decision = AdminAuthorization("secret").check("bearer secret")

        assert decision.action == "permit"
        assert decision.reason == "admin_token"

    def test_the_secret_setting_is_accepted(self) -> None:
        from pydantic import SecretStr

        decision = AdminAuthorization(SecretStr("secret")).check("Bearer secret")

        assert decision.action == "permit"
