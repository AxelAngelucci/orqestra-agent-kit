# ADR 0002 — A fixed six-node LangGraph graph

## Context

The video's M6 pseudocode describes the agent loop as five steps (context → decide →
tool → verify → answer) plus a handoff path, and S7 fixes the corrected version: six
nodes named `contexto, decidir, herramienta, verificar, responder, persona`, a
conditional branch after `decidir`, and a retry branch after `verificar`. A free-form
ReAct loop would be easier to write and impossible to audit in the same way: the
business needs to know which tool ran, why, and what happened when a tool failed.

## Decision

Compile the graph once in `agent/graph.py::build_graph`, with the S7 edges verbatim:

```
START -> contexto -> decidir
decidir -> {usar_tool: herramienta, responder, derivar: persona}
herramienta -> verificar
verificar -> {ok: responder, reintentar: decidir}
responder -> END
persona   -> END
```

- The state is `agent/state.py::Estado`, a `TypedDict` with `total=False`; nodes return
  partial updates.
- Routing is pure functions (`route_after_decidir`, `route_after_verificar`) so the
  contract is unit-testable without an LLM (`tests/unit/agent/test_graph_routing.py`
  asserts the edge table).
- The retry budget is `MAX_ITERATIONS = 4`; `verificar` returns `{"status": "reintentar"}`
  only while it lasts.
- The two refused-call exits of `herramienta` return
  `langgraph.types.Command(goto="persona")` with the audit fields in `update`, instead
  of adding an extra conditional edge. `Command.goto` is LangGraph's supported way for a
  node to choose its successor (the same mechanism `interrupt()` resumption uses).
- Persistence is a checkpointer keyed by `thread_id = ConversationRef.key`
  (`{channel}:{channel_account_id}:{customer_id}`); `STORE_ADAPTER=postgres` uses
  `AsyncPostgresSaver.from_conn_string` and calls `setup()` once, as the LangGraph
  Postgres checkpointer documentation requires for first use.

## Consequences

- The loop is deterministic in shape: every run passes through the same nodes, so the
  `latency` events are comparable across conversations and the trail is replayable.
- One tool call per turn. Multi-tool answers are expressed as several turns
  (`verificar → decidir`), which keeps `tool_call` events one-to-one with tool runs.
- Approval and blocking reuse the handoff node instead of adding nodes; the trade-off is
  that `persona` must derive its summary from `tool_call.error` when it is reached that
  way (`AgentService._handoff_summary(state, reason="approval"|"blocked", detail=...)`).
- A new node means changing the contract, the edge table and the docs together; the
  graph test fails otherwise.
