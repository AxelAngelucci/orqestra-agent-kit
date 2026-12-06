"""Permission policy: auto tools, approval thresholds, deny by default."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
import yaml

from agent_kit.agent.permissions import (
    Allowed,
    Blocked,
    NeedsApproval,
    PermissionPolicy,
)

POLICY = PermissionPolicy(
    auto=("crm_*", "kb_search", "docs__*"),
    approval_required={"erp_create_quote": {"total": 5000}},
    blocked=("erp_delete_*",),
)


def test_auto_tool_is_allowed() -> None:
    verdict = POLICY.evaluate("kb_search", {"query": "garantia"})

    assert isinstance(verdict, Allowed)


def test_auto_pattern_matches_a_sibling_tool() -> None:
    assert isinstance(POLICY.evaluate("crm_add_note", {"contact_id": "c1", "text": "hi"}), Allowed)


def test_threshold_exceeded_requires_approval() -> None:
    verdict = POLICY.evaluate("erp_create_quote", {"product": "sedan", "total": Decimal("6000")})

    assert isinstance(verdict, NeedsApproval)
    assert "total" in verdict.reason
    assert "5000" in verdict.reason


def test_threshold_boundary_is_still_auto() -> None:
    assert isinstance(POLICY.evaluate("erp_create_quote", {"total": 5000}), Allowed)
    assert isinstance(POLICY.evaluate("erp_create_quote", {"total": 4999}), Allowed)


def test_missing_threshold_argument_requires_approval() -> None:
    verdict = POLICY.evaluate("erp_create_quote", {"product": "sedan"})

    assert isinstance(verdict, NeedsApproval)
    assert "total" in verdict.reason


def test_unknown_tool_is_blocked_by_default() -> None:
    verdict = POLICY.evaluate("shell_exec", {"cmd": "ls"})

    assert isinstance(verdict, Blocked)
    assert "shell_exec" in verdict.reason


def test_blocked_pattern_wins_over_auto() -> None:
    verdict = POLICY.evaluate("erp_delete_order", {"order_id": "order-1"})

    assert isinstance(verdict, Blocked)


def test_mcp_tool_names_honour_the_policy() -> None:
    assert isinstance(POLICY.evaluate("docs__search", {"q": "x"}), Allowed)

    verdict = POLICY.evaluate("unknown_server__search", {"q": "x"})
    assert isinstance(verdict, Blocked)


def test_prefix_pattern_does_not_match_an_mcp_tool_name() -> None:
    policy = PermissionPolicy(auto=("crm_*",))

    assert isinstance(policy.evaluate("crm_add_note", {}), Allowed)
    assert isinstance(policy.evaluate("crm__delete_all", {}), Blocked)


def test_explicit_mcp_server_pattern_matches_its_tools() -> None:
    policy = PermissionPolicy(auto=("crm_*", "crm__*"))

    assert isinstance(policy.evaluate("crm__delete_all", {}), Allowed)


def test_approval_gate_pattern_does_not_match_an_mcp_tool_name() -> None:
    policy = PermissionPolicy(approval_required={"erp_*": {"total": 100}})

    assert isinstance(policy.evaluate("erp_create_quote", {"total": 500}), NeedsApproval)
    assert isinstance(policy.evaluate("erp__create_quote", {"total": 500}), Blocked)


def test_shipped_config_blocks_dangerous_mcp_tools() -> None:
    policy = PermissionPolicy.from_yaml(Path("config/permissions.yaml"))

    assert isinstance(policy.evaluate("crm__delete_all", {}), Blocked)
    assert isinstance(policy.evaluate("docs__search", {}), Blocked)
    assert isinstance(policy.evaluate("crm_add_note", {}), Allowed)


def test_from_yaml_reads_the_documented_schema(tmp_path: Path) -> None:
    path = tmp_path / "permissions.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "auto": ["kb_search"],
                "approval_required": {"erp_create_quote": {"total": 1000}},
                "blocked": ["shell_exec"],
            }
        ),
        encoding="utf-8",
    )

    policy = PermissionPolicy.from_yaml(path)

    assert isinstance(policy.evaluate("kb_search", {}), Allowed)
    assert isinstance(policy.evaluate("erp_create_quote", {"total": 2000}), NeedsApproval)
    assert isinstance(policy.evaluate("shell_exec", {}), Blocked)
    assert isinstance(policy.evaluate("crm_add_note", {}), Blocked)


def test_from_yaml_rejects_unknown_keys(tmp_path: Path) -> None:
    path = tmp_path / "permissions.yaml"
    path.write_text(yaml.safe_dump({"everything": ["*"]}), encoding="utf-8")

    with pytest.raises(ValueError, match="unknown permission keys"):
        PermissionPolicy.from_yaml(path)


def test_from_yaml_rejects_a_malformed_threshold(tmp_path: Path) -> None:
    path = tmp_path / "permissions.yaml"
    path.write_text(
        yaml.safe_dump({"approval_required": {"erp_create_quote": 5000}}),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="approval_required"):
        PermissionPolicy.from_yaml(path)


def test_shipped_config_file_covers_every_native_tool() -> None:
    policy = PermissionPolicy.from_yaml(Path("config/permissions.yaml"))

    from agent_kit.agent.tools import NATIVE_TOOL_NAMES

    for name in NATIVE_TOOL_NAMES:
        verdict = policy.evaluate(name, {})
        assert not isinstance(verdict, Blocked), f"{name} is blocked by config/permissions.yaml"


def test_missing_file_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        PermissionPolicy.from_yaml(tmp_path / "nope.yaml")
