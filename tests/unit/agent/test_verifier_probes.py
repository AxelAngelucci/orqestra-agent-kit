"""Independent regression probes: permission guard, handoff, follow-up cutoff."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from tests.contract.support import MemoryInbox
from tests.unit.agent.support import (
    BUSINESS,
    NOW,
    ScriptedDecider,
    StaticQualifications,
    follow_up_job,
    inbound,
    make_ports,
    qualification,
    ref,
)

from agent_kit.agent.graph import MAX_ITERATIONS, build_graph
from agent_kit.agent.permissions import Blocked, PermissionPolicy
from agent_kit.agent.service import build_agent_service
from agent_kit.config import Settings
from agent_kit.domain import Approval, Decision, InboxStatus

SHIPPED = PermissionPolicy.from_yaml(Path(__file__).parents[3] / "config" / "permissions.yaml")


def test_unlisted_mcp_tool_is_blocked_by_the_shipped_policy() -> None:
    assert isinstance(SHIPPED.evaluate("docs__search", {}), Blocked)


def test_prefix_pattern_does_not_autowhitelist_an_mcp_server_named_crm() -> None:
    assert isinstance(SHIPPED.evaluate("crm__delete_all", {}), Blocked)


async def test_rejected_approval_touches_store_inbox_and_audit() -> None:
    inbox = MemoryInbox()
    ports = make_ports(inbox=inbox)
    service = build_agent_service(
        Settings(),
        ports,
        decider=ScriptedDecider(),
        qualifier=StaticQualifications(qualification()),
        business=BUSINESS,
        policy=SHIPPED,
    )
    await ports.approvals.create(
        Approval(
            id="ap-1",
            conversation=ref(),
            tool="erp_create_quote",
            args={"total": 9000},
        )
    )
    await ports.approvals.decide("ap-1", "rejected", "ana")
    result = await service.resume_approval("ap-1")
    assert (await ports.store.get(ref())).status is InboxStatus.OPEN
    assert result.status is InboxStatus.OPEN
    assert ports.inbox.notes and ports.inbox.labels and ports.inbox.notifications


async def test_follow_up_with_a_naive_scheduled_at_does_not_crash() -> None:
    ports = make_ports()
    await ports.store.append_history(ref(), [inbound("hola", at=NOW + timedelta(minutes=5))])
    service = build_agent_service(
        Settings(),
        ports,
        decider=ScriptedDecider(),
        qualifier=StaticQualifications(qualification()),
        business=BUSINESS,
        policy=SHIPPED,
    )
    await service.handle_job(
        follow_up_job(payload={"step_hours": 1, "scheduled_at": "2026-01-15T12:00:00"})
    )


class AlwaysRetry:
    def __init__(self) -> None:
        self.decisions = 0

    async def node_contexto(self, state):
        return {}

    async def node_decidir(self, state):
        self.decisions += 1
        return {
            "iteration": state.get("iteration", 0) + 1,
            "decision": Decision(
                action="use_tool",
                tool="kb_search",
                tool_args={"query": "x"},
                reasoning="loop",
            ),
        }

    async def node_herramienta(self, state):
        return {}

    async def node_verificar(self, state):
        return {"verification": {"status": "reintentar", "reason": "always"}}

    async def node_responder(self, state):
        return {"reply": "done"}

    async def node_persona(self, state):
        return {}


async def test_always_retrying_verification_terminates_at_the_cap() -> None:
    stub = AlwaysRetry()
    final = await build_graph(stub).ainvoke(
        {"conversation": ref(), "messages": [], "iteration": 0},
        config={"configurable": {"thread_id": "probe-cap"}},
    )
    assert stub.decisions == MAX_ITERATIONS
    assert final["reply"] == "done"


async def test_execute_approved_refuses_a_tool_the_policy_blocks() -> None:
    from pydantic import BaseModel

    from agent_kit.agent.hooks import Hooks
    from agent_kit.agent.tools import ToolRegistry, ToolSpec

    runs: list[str] = []

    class Args(BaseModel):
        pass

    async def runner(ctx, args):
        runs.append("ran")
        return {"ok": True}

    hooks = Hooks(
        tools=ToolRegistry([ToolSpec("shell_exec", "sh", Args, runner, ("ok",))]),
        policy=PermissionPolicy(blocked=("shell_exec",)),
    )
    record = await hooks.execute_approved(
        "shell_exec",
        {},
        approval=Approval(
            id="a", conversation=ref(), tool="shell_exec", args={}, status="approved"
        ),
    )
    assert runs == []
    assert record.status.value == "blocked"
