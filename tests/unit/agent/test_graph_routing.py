"""Graph shape (S7) and the routing predicates of the two conditional edges."""

from __future__ import annotations

from typing import Any

from langgraph.checkpoint.memory import InMemorySaver
from tests.unit.agent.support import ref

from agent_kit.agent.graph import (
    MAX_ITERATIONS,
    NODE_NAMES,
    build_graph,
    checkpointer_for,
    route_after_decidir,
    route_after_verificar,
)
from agent_kit.config import Settings, StoreAdapter
from agent_kit.domain import Decision
from agent_kit.guardrails.model.loop_cap import MAX_ITERATIONS as GUARDRAIL_LOOP_CAP


def test_the_loop_cap_comes_from_the_guardrails_package() -> None:
    assert MAX_ITERATIONS == GUARDRAIL_LOOP_CAP == 4


def test_six_nodes_are_declared() -> None:
    assert NODE_NAMES == (
        "contexto",
        "decidir",
        "herramienta",
        "verificar",
        "responder",
        "persona",
    )


def test_decision_actions_route_to_the_documented_branches() -> None:
    assert route_after_decidir(
        {"decision": Decision(action="respond", reasoning="r", reply="x")}
    ) == ("responder")
    assert route_after_decidir(
        {"decision": Decision(action="use_tool", reasoning="r", tool="erp_stock")}
    ) == ("usar_tool")
    assert route_after_decidir({"decision": Decision(action="handoff", reasoning="r")}) == "derivar"


def test_missing_decision_routes_to_handoff() -> None:
    assert route_after_decidir({}) == "derivar"
    assert route_after_decidir({"decision": None}) == "derivar"


def test_verification_routes_ok_and_retry() -> None:
    assert route_after_verificar({"verification": {"status": "ok"}}) == "ok"
    assert route_after_verificar({"verification": {"status": "reintentar"}, "iteration": 1}) == (
        "reintentar"
    )


def test_retry_stops_at_the_iteration_cap() -> None:
    state: dict[str, Any] = {"verification": {"status": "reintentar"}, "iteration": MAX_ITERATIONS}

    assert route_after_verificar(state) == "ok"


def test_missing_verification_means_ok() -> None:
    assert route_after_verificar({}) == "ok"


def test_memory_store_uses_the_in_memory_checkpointer() -> None:
    assert isinstance(checkpointer_for(Settings(store_adapter=StoreAdapter.MEMORY)), InMemorySaver)


def test_postgres_store_is_left_to_the_runtime_checkpointer() -> None:
    assert checkpointer_for(Settings(store_adapter=StoreAdapter.POSTGRES)) is None


class StubNodes:
    """Minimal node set so the graph compiles without a full service."""

    async def node_contexto(self, state: dict[str, Any]) -> dict[str, Any]:
        return {"messages": state.get("messages") or []}

    async def node_decidir(self, state: dict[str, Any]) -> dict[str, Any]:
        return {
            "decision": Decision(action="respond", reasoning="stub", reply="hola"),
            "iteration": 1,
        }

    async def node_herramienta(self, state: dict[str, Any]) -> dict[str, Any]:
        return {}

    async def node_verificar(self, state: dict[str, Any]) -> dict[str, Any]:
        return {"verification": {"status": "ok"}}

    async def node_responder(self, state: dict[str, Any]) -> dict[str, Any]:
        decision = state.get("decision")
        return {"reply": decision.reply if decision is not None else None}

    async def node_persona(self, state: dict[str, Any]) -> dict[str, Any]:
        return {}


def compiled(
    checkpointer: Any = None,
) -> Any:
    return build_graph(StubNodes(), checkpointer=checkpointer)


def test_graph_edges_match_the_contract() -> None:
    graph = compiled().get_graph()
    edges = {(edge.source, edge.target) for edge in graph.edges}

    assert ("__start__", "contexto") in edges
    assert ("contexto", "decidir") in edges
    assert ("decidir", "herramienta") in edges
    assert ("decidir", "responder") in edges
    assert ("decidir", "persona") in edges
    assert ("herramienta", "verificar") in edges
    assert ("verificar", "responder") in edges
    assert ("verificar", "decidir") in edges
    assert ("responder", "__end__") in edges
    assert ("persona", "__end__") in edges


async def test_graph_runs_the_respond_branch_end_to_end() -> None:
    graph = build_graph(StubNodes(), checkpointer=InMemorySaver())

    final = await graph.ainvoke(
        {"conversation": ref(), "messages": [], "iteration": 0},
        config={"configurable": {"thread_id": ref().key}},
    )

    assert final["reply"] == "hola"
    assert final["iteration"] == 1


def test_explicit_checkpointer_is_used() -> None:
    saver = InMemorySaver()

    graph = build_graph(StubNodes(), checkpointer=saver)

    assert graph.checkpointer is saver
