# Architecture

`agent_kit` is a hexagonal (ports and adapters) application: a pure domain, a set of
typing protocols, an agent core that only depends on those protocols, and adapters
that can be swapped from configuration. Nothing in the agent core imports an adapter.

## Layers

| Layer | Package | Rule |
|---|---|---|
| Domain | `src/agent_kit/domain/` | Pure dataclasses and enums, no I/O. `ConversationRef`, `InboundMessage`, `OutboundMessage`, `Contact`, `LeadQualification`, `Decision`, `ToolCallRecord`, `HandoffSummary`, `Approval`, `AuditEvent`, `BusinessProfile`, `Slot`, `Snippet`, `QuoteDraft`… |
| Ports | `src/agent_kit/ports/` | `typing.Protocol` definitions, all `runtime_checkable`: `ChannelGateway`, `Inbox`, `CRM`, `ERP`, `Calendar`, `KnowledgeBase`, `ConversationStore`, `Queue`, `AuditLog`, `ApprovalStore`, `Scheduler`, `Notifier`. `ports/__init__.py` groups one wired set in the `Ports` dataclass. |
| Agent core | `src/agent_kit/agent/`, `subagents/`, `observability/` | The six-node graph, the decider, the tool registry, the hooks, the permission policy, the skills/business/prompt loaders, the subagents and the audit recorder. Depends on ports, never on adapters. |
| Guardrails | `src/agent_kit/guardrails/` | Every rule that protects the agent, at four points of the loop (`inbound`, `model`, `tool`, `outbound`), plus the operator rules of `ops/`. Depends on domain, ports and agent helpers; nothing depends on its internals except through the pipeline. |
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

## Business content: three folders

Everything a business owner edits lives outside the Python packages, in Spanish, and
carries no logic:

| Folder | What lives there | Loaded by |
|---|---|---|
| `config/NEGOCIO.md` | The business file (canvas N10, CLAUDE.md-style): name, hours, services, policies, tone, what the agent may promise or escalate | `agent/skills.py::load_business_profile` → `domain/business.py` |
| `config/skills/*.md` | Short procedures with YAML front matter and triggers (canvas N16) | `agent/skills.py::SkillLibrary` |
| `prompts/*.md` | One instruction template per agent role (canvas N5–N9, N12–N15): `sistema`, `decidir`, `responder`, `calificar`, `agendar`, `consultar-erp`, `seguimiento`, `verificar`, `resumir-handoff` | `agent/prompts.py::PromptLibrary` |

A prompt template is markdown with a YAML front matter (`name`, `description`,
`variables`) and a body of `{{ variable }}` placeholders; dotted paths read the business
file (`{{ negocio.tono }}`, `{{ negocio.politicas }}`). The loader rejects a placeholder
the template does not declare, a declared variable no placeholder uses, a duplicated name
and a missing folder, and `render` raises `PromptError` naming the template and the
variable whenever a value is missing. `build_agent_service` loads the folder during
startup, so a broken template stops the deployment instead of failing mid-conversation,
and `prompts_dir(settings)` resolves `PROMPTS_DIR` next to `BUSINESS_CONFIG_DIR`.

The rendering rules live in `agent/prompts.py`, never in the templates: a sequence renders
as a bullet list, a mapping as `- key: value`, and a line whose placeholders are all empty
disappears together with the markdown heading above it, which is how one template covers
optional sections. No prompt text stays inline in Python either:
`tests/unit/agent/test_prompts.py` fails when a string literal longer than 120 characters
appears in `agent/` or `subagents/` outside a docstring.

## Architecture map (canvas M4, N1–N22) to code

The video's M4 canvas numbers its boxes N1–N22. The table below keeps that exact
numbering and order — N1 is the customer's channel, N9 the reply, N22 the team persona —
and maps each box to the module that implements it today. Box names are the canvas's,
written in English; graph node identifiers (`contexto`, `decidir`, `herramienta`,
`verificar`, `responder`, `persona`) and the business files (`NEGOCIO.md`,
`config/skills/*.md`) keep their original names.

Every arrow on the canvas is labelled with what travels along it, and the two flows
further down this page trace those same arrows and name that payload: the "Chatwoot
pending/open cycle" section follows the `InboxStatus` that travels, and "One message, end
to end" follows the traffic hop by hop — `InboundMessage` from the channel into the queue
(N1 → N4), the debounced batch into the graph (N4 → N5…N9), the `Estado` between nodes,
and either the reply text (N9) or a `HandoffSummary` (N22) on the way out.

| # | Box (canvas order) | Module |
|---|---|---|
| N1 | Customer over WhatsApp (and other channels) | `adapters/channels/{whatsapp_meta,email_imap,sms_twilio}/gateway.py`, `domain/messages.py` |
| N2 | WhatsApp Business API / webhook (audio → transcription, image → description) | Meta path: `adapters/channels/whatsapp_meta/gateway.py::parse_inbound` (`Attachment` for audio and image); Chatwoot path: `adapters/inbox/chatwoot/gateway.py::parse_inbound` |
| N3 | Chatwoot (inbox + AgentBot) | `adapters/inbox/chatwoot/{client,webhook,inbox,gateway}.py`, `adapters/crm/chatwoot/crm.py` |
| N4 | Gateway + queue (signature, order per conversation, burst grouping) | `gateway/app.py` (`POST /webhooks/{channel}`, `GET /webhooks/{channel}`), `ports/queue.py`, `adapters/queue/{memory,redis}.py` |
| N5 | Context | `agent/service.py::node_contexto`, `agent/skills.py`, `agent/prompts.py` |
| N6 | Decide | `agent/service.py::node_decidir`, `agent/decider.py`, `prompts/{sistema,decidir}.md` |
| N7 | Tool | `agent/service.py::node_herramienta`, `agent/tools.py`, `agent/mcp_tools.py` |
| N8 | Verify | `agent/service.py::node_verificar`, `agent/graph.py::route_after_verificar` |
| N9 | Respond | `agent/service.py::node_responder`, `prompts/responder.md`, `ports/channel_gateway.py::send` |
| N10 | `NEGOCIO.md` (CLAUDE.md-style) | `config/NEGOCIO.md`, `domain/business.py`, `agent/skills.py::load_business_profile` |
| N11 | Per-customer memory (checkpointer) | `ports/store.py`, `adapters/store/{memory,postgres}.py`, `agent/graph.py` (`checkpointer_for`, `postgres_checkpointer`) |
| N12 | Prospector / qualifier | `subagents/qualifier.py`, `prompts/calificar.md` |
| N13 | Scheduler | `subagents/scheduler.py`, `prompts/agendar.md`, `adapters/calendar/*` |
| N14 | ERP consultant | `subagents/erp_consultant.py`, `prompts/consultar-erp.md`, `adapters/erp/*` |
| N15 | Follow-up (24 h / 3 days / 7 days) | `subagents/follow_up.py`, `prompts/seguimiento.md`, `ports/scheduler.py`, `worker/runtime.py` (`Worker._run_due_jobs`) |
| N16 | Skills | `config/skills/*.md`, `agent/skills.py` |
| N17 | Tools / MCP (Agenda, CRM, ERP, RAG, Chatwoot) | `agent/tools.py` (native tools), `agent/mcp_tools.py`, `adapters/{crm,erp,calendar,kb}/*` |
| N18 | PRE hook | `agent/hooks.py::run_pre`, which calls `guardrails/tool/permissions.py::ToolPermissions.verdict`; the tool stage of the pipeline audits the verdict |
| N19 | POST hook | `agent/hooks.py::run_post`, inside the `tool` stage of `guardrails/` (module `tool/permissions.py` for the gate, `agent/hooks.py` for the record) |
| N20 | Permissions | `agent/permissions.py`, `config/permissions.yaml`, `guardrails/tool/permissions.py` (the rule), `ports/approvals.py`, `gateway/app.py` (`POST /admin/approvals/{approval_id}/decide`, guarded by `guardrails/ops/admin_auth.py`) |
| N21 | Logs and traces | `observability/{events,recorder,tracing}.py`, `ports/audit.py`, `adapters/store/*` (`AuditLog`) |
| N22 | Team persona (inbox: approval / handoff / take control) | `adapters/inbox/chatwoot/inbox.py`, `domain/conversation.py` (`Conversation.status`), `agent/service.py::node_persona`, `worker/runtime.py` (human-in-control skip), `gateway/app.py` (`/admin/*`) |

The guardrails of S11 have no box of their own on the canvas either: they are the
`inbound`, `model`, `tool` and `outbound` stages of `src/agent_kit/guardrails/`, built by
`guardrails/factory.py::build_guardrail_pipeline` and wired by `build_agent_service` (the
service runs the inbound stage before the graph and the outbound stage before a reply is
stored, `DeciderGuard` wraps every model call with the model stage, and `node_herramienta`
runs the tool stage next to the PRE hook). Every decision is audited as a `guardrail`
event; [guardrails.md](guardrails.md) has the table of every rule with its stage, module,
config keys and audit reasons.

Four things make those boxes run without having a box of their own on the canvas, so they
are listed here instead: the worker loop (`worker/runtime.py`: queue drain, scheduled-job
tick, IMAP polling), the `AgentService` entry points (`handle_batch`, `handle_job`,
`resume_approval`), the composition root (`composition.py`, the only place that knows which
adapter fills which port), and the deployment files (`deploy/docker-compose.yml`,
`Dockerfile`, `Makefile`, `GET /health` in `gateway/app.py`).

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
   `message` audit event per inbound message, `store.append_history`, then the `inbound`
   guardrails (step 5a below) and finally
   `graph.ainvoke(initial_state, {"configurable": {"thread_id": ref.key}})`.
5a. **Inbound guardrails** — `guardrails/inbound/` runs in order: `blocked_contacts`,
   `human_in_control`, `rate_limit`, `availability`, `abuse`, `off_topic`, `erp_availability`.
   The availability rule (`agent/schedule.py::decide`, read by the `availability` guardrail)
   reads `agent_availability` from `NEGOCIO.md` (default `always`) and, when the agent is
   scheduled, `BusinessHours.is_within(now)` converted to the profile `timezone`: `answer`
   permits the graph, `handoff` sends `away_message` and runs `_hold_for_the_team` → the
   shared `_hand_off` with the `horario-equipo` label, `silent` blocks and leaves the
   conversation `PENDING`. The same guardrail is asked before a scheduled job is sent, and
   reschedules it for the next agent window instead. The other reasons (a blocked contact, a
   rate limit, an abusive or off-topic message, a missing ERP) have their own effects and
   audit reasons in [guardrails.md](guardrails.md). Availability details:
   [permissions.md](permissions.md#availability-schedule).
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

`domain/audit.py::AuditEventType` has eight values, and every event is built by a
helper in `observability/events.py` (or `guardrails/base.py` for the last one) so a given
kind always carries the same fields:

| Type | Builder | Recorded by |
|---|---|---|
| `message` | `message_event` | `AgentService.handle_batch`, `_finish`, `_deliver`, `Worker` (skips) |
| `decision` | `decision_event`, `skip_event` | `node_decidir`, `handle_job` |
| `tool_call` | `tool_call_event` | `Hooks.run_post` (with `latency_ms`) |
| `latency` | `latency_event` | `AuditRecorder.measure`, one per graph node |
| `error` | `error_event` | hooks, `verificar`, blocked tools, approval rejection (`approval_rejected`), failed approved call (`approval_failed`), worker failures |
| `handoff` | `handoff_event` | `node_persona`; also on approval rejection or a failed approved call, through the shared `_hand_off` helper |
| `approval` | `approval_event` | `node_herramienta` (request) and `resume_approval` (decision) |
| `guardrail` | `guardrail_event` | `GuardrailPipeline` (every stage), `DeciderGuard` (a failed model call) and the channel gateways (a rejected delivery) |

`AuditRecorder` writes every event to the `AuditLog` port and keeps a per-run buffer
(the active recorder travels in a `contextvars.ContextVar`) so `HandleResult.events`
returns the trail of that run. See [observability.md](observability.md).
