"""The six-node agent loop (S7).

    START -> contexto -> decidir
    decidir -> {usar_tool: herramienta, responder, derivar: persona}
    herramienta -> verificar
    verificar -> {ok: responder, reintentar: decidir}   (iteration cap: 4)
    responder -> END
    persona -> END

``herramienta`` returns a :class:`langgraph.types.Command` for the two early exits
(needs approval, blocked): those calls jump to ``persona`` without running the tool,
which is the only way a refused call can reach the handoff node while the declarative
edges stay exactly as specified.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Any, Protocol

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command

from agent_kit.agent.state import Estado
from agent_kit.config import Settings, StoreAdapter
from agent_kit.guardrails.model.loop_cap import MAX_ITERATIONS

NODE_NAMES: tuple[str, ...] = (
    "contexto",
    "decidir",
    "herramienta",
    "verificar",
    "responder",
    "persona",
)

#: How many times the loop may go back to ``decidir`` after a failed verification.
#: The constant lives in the guardrails package (the model stage enforces it too).

NodeResult = Mapping[str, Any] | Command[Any]


class GraphNodes(Protocol):
    """What ``build_graph`` needs from the service."""

    async def node_contexto(self, state: Estado) -> NodeResult: ...

    async def node_decidir(self, state: Estado) -> NodeResult: ...

    async def node_herramienta(self, state: Estado) -> NodeResult: ...

    async def node_verificar(self, state: Estado) -> NodeResult: ...

    async def node_responder(self, state: Estado) -> NodeResult: ...

    async def node_persona(self, state: Estado) -> NodeResult: ...


def route_after_decidir(state: Estado) -> str:
    """Map the decision to the S7 branch names."""
    decision = state.get("decision")
    if decision is None:
        return "derivar"
    if decision.action == "use_tool":
        return "usar_tool"
    if decision.action == "respond":
        return "responder"
    return "derivar"


def route_after_verificar(state: Estado) -> str:
    """Retry only while the iteration budget lasts."""
    verification = state.get("verification") or {}
    if verification.get("status") != "reintentar":
        return "ok"
    if state.get("iteration", 0) >= MAX_ITERATIONS:
        return "ok"
    return "reintentar"


def checkpointer_for(settings: Settings) -> BaseCheckpointSaver[Any] | None:
    """The checkpointer for the configured store adapter.

    ``memory`` gets an ``InMemorySaver``. ``postgres`` returns ``None`` on purpose:
    the ``AsyncPostgresSaver`` opens a psycopg connection, so the worker enters
    :func:`postgres_checkpointer` and passes the saver to ``build_agent_service``.
    """
    if settings.store_adapter is StoreAdapter.MEMORY:
        return InMemorySaver()
    return None


@asynccontextmanager
async def postgres_checkpointer(settings: Settings) -> AsyncIterator[BaseCheckpointSaver[Any]]:
    """Open the Postgres checkpointer and create its tables once.

    Raises:
        ValueError: when ``STORE_ADAPTER`` is not ``postgres``.
    """
    if settings.store_adapter is not StoreAdapter.POSTGRES:
        raise ValueError("postgres_checkpointer requires STORE_ADAPTER=postgres")
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

    # SQLAlchemy-style DSNs (postgresql+asyncpg://...) are not understood by psycopg.
    psycopg_dsn = settings.postgres_dsn.replace("+asyncpg", "", 1)
    async with AsyncPostgresSaver.from_conn_string(psycopg_dsn) as saver:
        await saver.setup()
        yield saver


def build_graph(
    service: GraphNodes,
    *,
    checkpointer: BaseCheckpointSaver[Any] | None = None,
) -> CompiledStateGraph[Estado, None, Estado, Estado]:
    """Compile the S7 graph around ``service``'s node implementations."""
    builder: StateGraph[Estado, None, Estado, Estado] = StateGraph(Estado)

    builder.add_node("contexto", service.node_contexto)
    builder.add_node("decidir", service.node_decidir)
    builder.add_node("herramienta", service.node_herramienta)
    builder.add_node("verificar", service.node_verificar)
    builder.add_node("responder", service.node_responder)
    builder.add_node("persona", service.node_persona)

    builder.add_edge(START, "contexto")
    builder.add_edge("contexto", "decidir")
    builder.add_conditional_edges(
        "decidir",
        route_after_decidir,
        {"usar_tool": "herramienta", "responder": "responder", "derivar": "persona"},
    )
    builder.add_edge("herramienta", "verificar")
    builder.add_conditional_edges(
        "verificar",
        route_after_verificar,
        {"ok": "responder", "reintentar": "decidir"},
    )
    builder.add_edge("responder", END)
    builder.add_edge("persona", END)

    return builder.compile(checkpointer=checkpointer)


__all__ = [
    "MAX_ITERATIONS",
    "NODE_NAMES",
    "GraphNodes",
    "build_graph",
    "checkpointer_for",
    "postgres_checkpointer",
    "route_after_decidir",
    "route_after_verificar",
]
