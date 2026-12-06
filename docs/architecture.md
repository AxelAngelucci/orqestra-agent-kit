# Architecture

`agent_kit` is a hexagonal (ports and adapters) application: a pure domain, a set of
typing protocols, an agent core that only depends on those protocols, and adapters
that can be swapped from configuration. Nothing in the agent core imports an adapter.

## Layers

| Layer | Package | Rule |
|---|---|---|
| Domain | `src/agent_kit/domain/` | Pure dataclasses and enums, no I/O. `ConversationRef`, `InboundMessage`, `OutboundMessage`, `Contact`, `LeadQualification`, `Decision`, `ToolCallRecord`, `HandoffSummary`, `Approval`, `AuditEvent`, `BusinessProfile`, `Slot`, `Snippet`, `QuoteDraft`… |
| Ports | `src/agent_kit/ports/` | `typing.Protocol` definitions, all `runtime_checkable`: `ChannelGateway`, `Inbox`, `CRM`, `ERP`, `Calendar`, `KnowledgeBase`, `ConversationStore`, `Queue`, `AuditLog`, `ApprovalStore`, `Scheduler`, `Notifier`. `ports/__init__.py` groups one wired set in the `Ports` dataclass. |
| Agent core | `src/agent_kit/agent/`, `subagents/`, `observability/` | The six-node graph, the decider, the tool registry, the hooks, the permission policy, the skills/business loaders, the subagents and the audit recorder. Depends on ports, never on adapters. |
| Adapters | `src/agent_kit/adapters/` | One package per port implementation. An adapter may import `agent_kit.domain`, `agent_kit.ports` and `agent_kit.config` — never another adapter. |
| Delivery | `src/agent_kit/gateway/`, `src/agent_kit/worker/` | FastAPI app (webhooks, `/health`, `/admin/*`) and the queue worker. |
| Composition | `src/agent_kit/composition.py` | The only place that knows which adapter satisfies which port: `build_ports(settings)`, `prepare_ports(ports)` (startup work), `build_runtime(settings) -> (Ports, AgentService)`. |

`Settings` (`src/agent_kit/config.py`) is the adapter switchboard: one enum per port
(`CrmAdapter`, `ErpAdapter`, `CalendarAdapter`, `KnowledgeBaseAdapter`,
`StoreAdapter`, `QueueAdapter`, `InboxAdapter`), one toggle per channel, secrets as
`SecretStr`, and a `model_validator` that refuses to start when an adapter is selected
without its credentials.

Two processes share the same container:

- `uvicorn agent_kit.gateway.main:app` — receives webhooks, enqueues, serves `/health` and `/admin/*`.
- `python -m agent_kit.worker` — drains the queue, runs scheduled jobs, polls email, sends replies.

## Architecture map (M4, N1–N22) to code

The video's M4 diagram numbers its boxes N1–N22. This is that map translated to this
repository: every row is a real module that exists today.

| # | Box | Module |
|---|---|---|
| N1 | Customer and channel surfaces | `adapters/channels/whatsapp_meta/gateway.py`, `adapters/channels/sms_twilio/gateway.py`, `adapters/channels/email_imap/gateway.py`, `adapters/inbox/chatwoot/gateway.py` |
| N2 | HTTP edge and webhook route | `gateway/app.py` (`POST /webhooks/{channel}`, `GET /webhooks/{channel}`) |
| N3 | Signature and payload validation | `parse_inbound` of each gateway; `adapters/inbox/chatwoot/webhook.py` (`verify_signature`, `parse_event`) |
| N4 | Email polling | `adapters/channels/email_imap/gateway.py` (`EmailPoller`), driven by `worker/runtime.py` |
| N5 | Inbound buffer and debounce | `ports/queue.py`, `adapters/queue/memory.py`, `adapters/queue/redis.py` |
| N6 | Worker loop (dequeue / jobs / poll) | `worker/runtime.py` (`Worker.run_once`), `worker/__main__.py` |
| N7 | Human-in-control gate | `worker/runtime.py::Worker._handle_batch` + `domain/conversation.py` (`Conversation.status`) |
| N8 | Agent entry points | `agent/service.py::AgentService.handle_batch`, `handle_job`, `resume_approval` |
| N9 | `contexto` node (business, transcript, contact, lead, skills) | `agent/service.py::node_contexto`, `agent/skills.py`, `subagents/qualifier.py` |
| N10 | `decidir` node (structured decision) | `agent/service.py::node_decidir`, `agent/decider.py::LLMDecider`, `agent/graph.py::route_after_decidir` |
| N11 | Tool registry (native + MCP) | `agent/tools.py` (`ToolSpec`, `ToolRegistry`, `native_tools`), `agent/mcp_tools.py` |
| N12 | PRE/POST hooks | `agent/hooks.py` (`run_pre`, `run_post`, `execute`, `execute_approved`) |
| N13 | Permissions | `agent/permissions.py`, `config/permissions.yaml` |
| N14 | `herramienta` node | `agent/service.py::node_herramienta` |
| N15 | `verificar` node (retry budget) | `agent/service.py::node_verificar`, `agent/graph.py::route_after_verificar`, `MAX_ITERATIONS` |
| N16 | `responder` node (reply text) | `agent/service.py::node_responder`, `agent/decider.py::LLMDecider.compose` |
| N17 | `persona` node and handoff | `agent/service.py::node_persona`, `adapters/inbox/chatwoot/inbox.py` |
| N18 | Business integrations (CRM, ERP, calendar, knowledge) | `ports/{crm,erp,calendar,knowledge}.py`, `adapters/{crm,erp,calendar,kb}/` |
| N19 | Memory (transcript + graph checkpoints) | `ports/store.py`, `adapters/store/{memory,postgres}.py`, `agent/graph.py::checkpointer_for`, `postgres_checkpointer` |
| N20 | Subagents and scheduled follow-ups | `subagents/{qualifier,scheduler,erp_consultant,follow_up}.py`, `ports/scheduler.py`, `worker/runtime.py::Worker._run_due_jobs` |
| N21 | Logs, audit and traces | `observability/events.py`, `observability/recorder.py`, `observability/tracing.py`, `ports/audit.py` |
| N22 | Admin API and deployment | `gateway/app.py` (`/health`, `/admin/*`), `deploy/docker-compose.yml`, `Dockerfile`, `Makefile` |

## The six-node graph (S7)

`agent/graph.py::build_graph` compiles exactly these nodes and edges:

```
START -> contexto -> decidir
decidir -> {usar_tool: herramienta, responder, derivar: persona}
herramienta -> verificar
verificar -> {ok: responder, reintentar: decidir}
responder -> END
persona   -> END
```

- Node names are the contract: `NODE_NAMES = ("contexto", "decidir", "herramienta", "verificar", "responder", "persona")`.
- `Estado` (`agent/state.py`) is the `TypedDict` state; each node returns only the keys it changes.
- `route_after_decidir` maps `Decision.action` (`use_tool` / `respond` / `handoff`) to the
  branch labels; a missing decision routes to `persona`.
- `route_after_verificar` returns to `decidir` only while `iteration < MAX_ITERATIONS`
  (4); after that it goes to `responder`.
- The two early exits of `herramienta` (a tool that `NeedsApproval` or is `Blocked`)
  return a `langgraph.types.Command(goto="persona")` instead of a state update, so the
  declarative edges stay exactly as specified while a refused call still reaches the
  handoff node.
- `thread_id` is `ConversationRef.key` = `"{channel}:{channel_account_id}:{customer_id}"`,
  which is what gives each customer (per channel and receiving account) its own
  checkpointed conversation.

Checkpointing: `checkpointer_for(settings)` returns `InMemorySaver()` for
`STORE_ADAPTER=memory` and `None` for `postgres`; in that case the process enters
`postgres_checkpointer(settings)`, which opens `AsyncPostgresSaver.from_conn_string`
and calls `setup()` once (LangGraph creates `checkpoint_migrations`, `checkpoints`,
`checkpoint_blobs` and `checkpoint_writes`) before passing the saver to
`build_agent_service`.

## Chatwoot pending/open cycle

Two status values matter to the agent (`domain/channel.py::InboxStatus`):
`PENDING` means the bot owns the conversation, `OPEN` means a human took it over.

| Step | Code |
|---|---|
| Bot answers a `pending` conversation | `adapters/inbox/chatwoot/gateway.py::parse_inbound` returns the message only when the event is signed, `message_type` is `incoming`, the message is not private, and the conversation status is not in `HUMAN_STATUSES` (`open`, `resolved`, `snoozed`) |
| Handoff | `agent/service.py::node_persona`, which calls the shared `_hand_off(state, summary, labels, reason)`: `store.set_status(OPEN)`, `inbox.set_status(OPEN)`, `inbox.add_private_note(note)`, `inbox.add_labels(labels)`, `inbox.notify_human(summary)`, `notifier.notify(...)`, CRM note + stage, `handoff` event. The same helper runs when an approval is rejected or an approved call fails |
| Chatwoot side of the handoff | `adapters/inbox/chatwoot/inbox.py` → `POST /conversations/{id}/toggle_status {"status": "open"}`, a private message, `POST /conversations/{id}/labels` |
| Human writes back / status changes | `conversation_status_changed` deliveries are mirrored into the `ConversationStore` by `_apply_status` |
| Return to the bot | a human sets the conversation back to `pending`; the next delivery is parsed and answered |
| Worker never overrides a human | `Worker._handle_batch` reads the stored conversation; when `status is InboxStatus.OPEN` it records `{"skipped": "human_in_control"}` and `ack`s the batch without calling the agent |

## One message, end to end

1. **Inbound** — the channel POSTs to `/webhooks/{channel}`. `gateway/app.py` calls
   `gateway.parse_inbound(raw_body, headers)`; invalid signatures, status callbacks and
   duplicates return `None` and the endpoint still answers `200` (empty body for
   WhatsApp, `{"status":"ok"}` otherwise) so senders do not retry.
2. **Enqueue** — the parsed `InboundMessage` goes to `ports.queue.enqueue(ref, message)`.
   The queue groups per conversation and holds messages for
   `QUEUE_DEBOUNCE_SECONDS` (8 s), returning at most `QUEUE_BATCH_SIZE` (20) per batch.
3. **Dequeue** — `Worker.run_once` calls `queue.dequeue_batch()`; each conversation is
   claimed, so two workers never take the same conversation.
4. **Human gate** — `Worker._handle_batch` skips and acks when the stored status is `OPEN`.
5. **Agent run** — `AgentService.handle_batch(ref, messages)`: `store.upsert`, one
   `message` audit event per inbound message, `store.append_history`, then
   `graph.ainvoke(initial_state, {"configurable": {"thread_id": ref.key}})`.
6. **Graph** — `contexto` reloads history + contact + qualification + skills, `decidir`
   returns a `Decision` (audited as a `decision` event), `herramienta` runs the tool
   through the hooks (audited as a `tool_call` event), `verificar` checks the result
   shape, `responder` writes the text (or `persona` hands off).
7. **Persist** — `_finish` appends the `OutboundMessage` to the transcript, records the
   outbound `message` event and sets the conversation status (`OPEN` after a handoff,
   otherwise `PENDING`).
8. **Deliver** — the worker sends `result.reply` through `ports.gateway_for(ref.channel).send(ref, text)` and `ack`s the batch. Failures are audited as `error` and the batch is `requeue`d for the next tick.

Scheduled work takes the same path from step 5: `handle_job(job)` builds the follow-up
or reminder, sends it through the channel and schedules the next rung
(`FollowUpBuilder`). A follow-up is skipped when the customer replied after it was
scheduled (`_customer_replied_after`), audited as a `decision` event with
`{"skipped": true, "reason": "customer_replied"}`.

## Audit events

`domain/audit.py::AuditEventType` has seven values, and every event is built by a
helper in `observability/events.py` so a given kind always carries the same fields:

| Type | Builder | Recorded by |
|---|---|---|
| `message` | `message_event` | `AgentService.handle_batch`, `_finish`, `_deliver`, `Worker` (skips) |
| `decision` | `decision_event`, `skip_event` | `node_decidir`, `handle_job` |
| `tool_call` | `tool_call_event` | `Hooks.run_post` (with `latency_ms`) |
| `latency` | `latency_event` | `AuditRecorder.measure`, one per graph node |
| `error` | `error_event` | hooks, `verificar`, blocked tools, approval rejection (`approval_rejected`), failed approved call (`approval_failed`), worker failures |
| `handoff` | `handoff_event` | `node_persona`; also on approval rejection or a failed approved call, through the shared `_hand_off` helper |
| `approval` | `approval_event` | `node_herramienta` (request) and `resume_approval` (decision) |

`AuditRecorder` writes every event to the `AuditLog` port and keeps a per-run buffer
(the active recorder travels in a `contextvars.ContextVar`) so `HandleResult.events`
returns the trail of that run. See [observability.md](observability.md).
