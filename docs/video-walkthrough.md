# Video walkthrough — script parts mapped to the repository

The video script has six parts. This page maps each one to the code and the test that
proves it on screen, so the recording can show a real file and a green test instead of a
slide.

Run everything with `make install && make env` first; each command below is a `uv run`
invocation of a test that already exists.

## 1. Hooks — PRE / POST around every tool call

Show:

- `src/agent_kit/agent/hooks.py` — `run_pre` (registry + argument schema + policy),
  `run_post` (audit + error detection), `execute`, `execute_approved`.
- `src/agent_kit/agent/permissions.py` — `Allowed`, `NeedsApproval`, `Blocked`,
  `PermissionPolicy.evaluate`, deny by default.
- `config/permissions.yaml` — `auto`, `approval_required` thresholds (`total: 5000`),
  `blocked`.

Prove:

```bash
uv run pytest -q tests/unit/agent/test_hooks.py tests/unit/agent/test_permissions.py
```

Talking points from the tests: `test_threshold_exceeded_needs_approval`,
`test_unknown_tool_is_blocked_by_default`, `test_blocked_pattern_wins_over_auto`,
`test_execute_never_runs_a_tool_that_needs_approval`,
`test_execute_approved_skips_the_threshold_gate_but_still_audits`,
`test_execute_approved_refuses_a_tool_the_policy_blocks`,
`test_tool_not_mentioned_in_the_policy_is_never_executed_by_mcp_names`, and the policy
probes in `tests/unit/agent/test_verifier_probes.py`
(`test_prefix_pattern_does_not_autowhitelist_an_mcp_server_named_crm`).

On screen, one line is worth showing twice: a 6 000 quote is not blocked, it becomes an
approval — the customer gets the handoff message and a human decides.

## 2. The map — architecture N1–N22 and the six-node graph

Show:

- `docs/architecture.md` — the layer table and the N1–N22 → module map, in canvas order:
  N1 the customer's channel, N2 the WhatsApp webhook, N3 Chatwoot, N4 gateway + queue,
  N5–N9 the agent loop (context → decide → tool → verify → respond), N10–N21 the
  supporting pieces, N22 the team persona (the sixth graph node). The numbers follow the
  canvas, so a row can be pointed at on screen and read straight from the diagram.
- `src/agent_kit/ports/__init__.py` — the `Ports` container (every port, one object).
- `src/agent_kit/agent/graph.py` — the six nodes, the two conditional edges, `Command`
  for the refused-call exits, `MAX_ITERATIONS = 4`.

Prove:

```bash
uv run pytest -q tests/unit/agent/test_graph_routing.py
```

`test_six_nodes_are_declared`, `test_decision_actions_route_to_the_documented_branches`,
`test_verification_routes_ok_and_retry`, `test_retry_stops_at_the_iteration_cap` and
`test_graph_edges_match_the_contract` are the visual proof that the diagram and the code
are the same object.

## 3. The four capabilities (subagents)

Show `src/agent_kit/subagents/`:

| Capability | File | What it does |
|---|---|---|
| Prospector / qualifier | `src/agent_kit/subagents/qualifier.py` | Four criteria (need, budget, urgency, decision maker) plus appointment; score 0–100; stage `new`/`qualifying`/`qualified`; keyword heuristics when there is no model |
| Scheduler | `src/agent_kit/subagents/scheduler.py` | Turns "esta semana, a la mañana" into concrete calendar options; reads the calendar only, never books |
| ERP consultant | `src/agent_kit/subagents/erp_consultant.py` | Stock, price, order status and balance answers that name their source (`erp.stock`, …) |
| Follow-up | `src/agent_kit/subagents/follow_up.py` | The 24 h / 72 h / 168 h ladder rendered from `config/skills/follow-up.md`, scheduling the next rung |

Skills and business content that drive them: `config/NEGOCIO.md`,
`config/skills/{qualify-lead,build-quote,reschedule-appointment,handoff,follow-up}.md`
and the loaders in `src/agent_kit/agent/skills.py` (front matter + trigger selection,
accent folding so `mañana` matches `manana`).

Prove:

```bash
uv run pytest -q tests/unit/subagents tests/unit/agent/test_skills.py
```

## 4. Logs — audit events and traces

Show:

- `src/agent_kit/observability/events.py` — one builder per `AuditEventType`
  (`message`, `decision`, `tool_call`, `latency`, `error`, `handoff`, `approval`).
- `src/agent_kit/observability/recorder.py` — `AuditRecorder`, `measure()` for node
  latency, the `ContextVar` that keeps concurrent conversations apart.
- `src/agent_kit/observability/tracing.py` — LangSmith only with
  `LANGSMITH_TRACING=true` **and** an API key.

Prove:

```bash
uv run pytest -q tests/unit/observability
uv run pytest -q tests/unit/gateway/test_app.py -k "audit or admin"
```

On screen: `GET /admin/conversations/{key}/audit` with the admin bearer token returns the
conversation's events (`supported: true` with the in-memory adapter). Tests:
`test_conversation_audit_returns_only_its_events`,
`test_conversation_audit_is_empty_for_an_unknown_key`,
`test_admin_routes_are_hidden_without_a_configured_token`.

## 5. The stack

Show, in this order:

1. `pyproject.toml` — Python ≥3.12, FastAPI, LangGraph, `langgraph-checkpoint-postgres`,
   `langchain-mcp-adapters`, SQLAlchemy/asyncpg, redis, httpx, pydantic-settings; dev
   group with pytest, ruff, mypy, respx, freezegun.
2. `config/env.example` — every variable, all defaults credential-free.
3. `Dockerfile` — one image, dependencies cached in their own layer, non-root user.
4. `deploy/docker-compose.yml` — `api`, `worker`, `postgres`, `redis`; Chatwoot is not here.
5. `Makefile` — `install`, `env`, `test`, `lint`, `typecheck`, `format`, `run-api`,
   `run-worker`, `compose-up`, `compose-down`.

Prove:

```bash
make test        # uv run pytest -q
make lint        # uv run ruff check .
make typecheck   # uv run mypy src
make compose-up  # then: curl localhost:8000/health
```

`/health` prints the selected adapter per port, the enabled channels and the queue
settings — a one-screen answer to "what is this deployment actually running".

## 6. End to end — the conversation (M7) and the governance trace (M8)

### M7 — one customer, six turns

`tests/integration/test_agent_conversation.py` replays the video's trace with the real
`AgentService`, the real `config/` content and the real permission policy, with scripted
decisions and in-memory doubles for the ports:

| Turn | What happens | Asserted |
|---|---|---|
| 1 | "busco una camioneta… presupuesto 25000… test drive esta semana" | Qualification is `hot`, `erp_stock` runs and is audited `ok`, reply mentions the stock |
| 2 | "¿qué horarios tienen?" | `calendar_free_slots` returns slots, audited with the result |
| 3 | "reservá el de las 9" | `calendar_reserve` creates one booking |
| 4 | "¿me guardás los datos?" | `crm_upsert_contact` creates the contact |
| 5 | "dejá el seguimiento anotado" | `crm_set_stage` moves the contact |
| 6 | "quiero hablar con una persona" | Handoff: status `OPEN`, inbox status `OPEN`, labels, inbox + notifier calls, CRM note, reply = handoff text |

Also asserted: the transcript keeps all twelve messages in order, five event types were
recorded (`message`, `decision`, `tool_call`, `latency`, `handoff`), no `error` event was
produced, and no ERP quote was created — the agent answered, it did not sell.

```bash
uv run pytest -q tests/integration/test_agent_conversation.py
```

The second test in the file, `test_trace_uses_one_thread_per_conversation`, shows the
checkpointer: `thread_id = ConversationRef.key`, and an unknown thread has empty state.

### M8 — the governance trace

The second trace in the script is the one where a human has to intervene. It lives in the
unit suite:

| Situation | Test |
|---|---|
| Tool needs approval (threshold crossed) | `tests/unit/agent/test_service.py::test_approval_branch_stores_the_approval_and_never_runs_the_tool` |
| Blocked tool | `tests/unit/agent/test_service.py::test_blocked_tool_hands_off_and_audits_the_error` |
| Tool failure, retry, then answer | `test_tool_failure_is_retried_and_then_answered`, `test_retry_loop_stops_at_the_iteration_cap` |
| Human approves → tool runs, reply sent | `test_resume_approved_approval_runs_the_tool_and_replies` |
| Human rejects → conversation stays human | `test_resume_rejected_approval_hands_the_conversation_to_a_human`, `test_resume_rejected_approval_touches_every_handoff_effect` |
| Approved call fails → handoff again | `test_resume_approved_call_that_fails_also_hands_off` |
| Human owns the conversation → worker skips | `tests/unit/worker/test_runtime.py::test_human_in_control_conversation_is_skipped_and_acked` |
| Decisions from the admin API | `tests/unit/gateway/test_app.py::...test_approving_resumes_the_pending_tool_call`, `test_rejecting_does_not_resume_the_tool_call` |
| MCP tool through the same hooks | `tests/unit/agent/test_service.py::test_mcp_tools_run_through_the_same_hooks` |

```bash
uv run pytest -q tests/unit/agent/test_service.py tests/unit/worker/test_runtime.py \
  tests/unit/gateway/test_app.py tests/unit/agent/test_verifier_probes.py
```

### Live demo

With `make compose-up` and only an `LLM_API_KEY` added to `.env`, the same conversation can
be shown on a real channel by pointing one provider at the agent:

- Chatwoot AgentBot `outgoing_url` → `http://localhost:8000/webhooks/whatsapp`, or
- Meta callback URL → the same path, or
- Twilio number webhook → `http://localhost:8000/webhooks/sms`

Then `/admin/conversations/{key}/audit` and `docker compose -f deploy/docker-compose.yml logs -f worker`
show the audit trail and the worker activity live.
