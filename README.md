# agent-kit

Deployable boilerplate of the multi-channel business agent from the IDEA-013 video:
a LangGraph agent that answers **WhatsApp, email and SMS**, qualifies leads, books
appointments, updates the **CRM**, queries the **ERP**, hands the conversation to a
human through an inbox (**Chatwoot**, deployed separately) and **logs every step**.
Python 3.12, FastAPI + LangGraph, hexagonal architecture (ports and adapters), Docker
Compose with Postgres and Redis.

The business content is Spanish (a car dealership, `config/`); all code, tests and
documentation are English.

## Features

| Area | What ships |
|---|---|
| Channels | WhatsApp through Chatwoot (AgentBot + signed webhook), WhatsApp direct (Meta Cloud API), SMS (Twilio), email (IMAP polling + SMTP) |
| Agent loop | Six-node LangGraph graph with a checkpointed per-conversation thread, a tool registry, PRE/POST hooks and deny-by-default permissions |
| Business tools | CRM (find/upsert contact, stage, note, next step), ERP (stock, price, order status, balance, quote, order), calendar (free slots, reserve, reschedule, cancel), knowledge base search, inbox notes and labels |
| Subagents | Lead qualifier, appointment scheduler, ERP consultant, follow-up ladder (24 h / 72 h / 168 h) |
| Integrations | In-memory adapters for every port (zero credentials), HubSpot CRM, Chatwoot contacts as CRM, generic REST/OpenAPI ERP, Google Calendar, markdown knowledge base |
| Human in control | Chatwoot `pending`/`open` cycle, private note + labels + notifier on handoff, worker skips conversations a human owns |
| Governance | `config/permissions.yaml` (auto / approval_required thresholds / blocked), `/admin/approvals/{id}/decide`, AuditEvent trail, optional LangSmith tracing |
| Extensibility | Any external MCP server (stdio or streamable HTTP) declared in `MCP_SERVERS`; its tools join the same registry, hooks and permissions as `<server>__<tool>` |

## Architecture at a glance

```mermaid
flowchart LR
  subgraph Channels
    WA[WhatsApp / Chatwoot]
    META[WhatsApp / Meta Cloud API]
    SMS[SMS / Twilio]
    MAIL[Email / IMAP + SMTP]
  end
  CH[ChannelGateway adapters] --> Q[Queue port]
  META --> CH
  SMS --> CH
  MAIL --> CH
  WA --> CH
  Q --> W[Worker]
  W --> S[AgentService]
  S --> G[LangGraph: contexto -> decidir -> herramienta -> verificar -> responder / persona]
  G --> T[Tool registry + PRE/POST hooks + permissions]
  T --> P[(Ports: CRM ERP Calendar KB Store Approvals Scheduler Inbox Audit Notifier)]
  G --> P
  W --> CH2[ChannelGateway.send]
  S --> INBOX[Inbox: Chatwoot pending/open]
```

Full layer map, the N1–N22 architecture map and the message flow: [docs/architecture.md](docs/architecture.md).

## Not a developer? Guided setup

Open this project with a coding agent (Claude Code, Pi, OpenCode, Cursor…) and ask it to
**set up the agent for your business**. The `setup-business` skill makes the agent walk
you through the configuration in plain language, one question at a time: what your
business does, which channels you use, where your clients and stock live, and what the
agent may do alone. You answer; it writes `config/NEGOCIO.md`, `.env` and the rest, then
runs the checks. See [`.agents/skills/setup-business/SKILL.md`](.agents/skills/setup-business/SKILL.md).

## Quick start

Requirements: Python 3.12, [uv](https://docs.astral.sh/uv/), Docker (only for
`make compose-up`).

```bash
make install     # uv sync: dependencies + the project in editable mode
make env         # copies config/env.example to .env (never overwrites an existing .env)
make test        # uv run pytest -q
make compose-up  # docker compose -f deploy/docker-compose.yml up --build -d
```

`make help` lists every target (`lint`, `typecheck`, `format`, `run-api`,
`run-worker`, `compose-down`).

### It runs with zero credentials

Every port defaults to an in-memory adapter (`CRM_ADAPTER=memory`,
`ERP_ADAPTER=memory`, `CALENDAR_ADAPTER=memory`, `KB_ADAPTER=memory`,
`STORE_ADAPTER=memory`, `QUEUE_ADAPTER=memory`, `INBOX_ADAPTER=none`) and every
channel toggle is `false`. `config/erp/memory.yaml` seeds a small demo catalogue and
`config/NEGOCIO.md` plus `config/skills/*.md` plus `config/knowledge/*.md` provide
the business content, so the API, the worker and the test suite run with no
credentials at all.

### What happens without `LLM_API_KEY`

`Settings.llm_configured` is `bool(llm_api_key or llm_base_url)`, and the decider is
always `LLMDecider`. Without a key:

- **Lead qualification still works**: the qualifier is built without a model and
  falls back to the keyword heuristics in `subagents/qualifier.py` (need, budget,
  urgency, decision maker, appointment; score 0–100; stage `new`/`qualifying`/`qualified`).
- **No decision is ever produced**: `LLMDecider.decide` calls `chat_model()`, which
  raises `RuntimeError("the LLM is not configured (set LLM_API_KEY or LLM_BASE_URL)")`;
  the exception is caught and degraded to `Decision(action="handoff", delegate="human")`.
  So every inbound conversation goes to the `persona` node, no tool runs, and the
  customer receives `handoff_message` from `config/NEGOCIO.md`
  (`"Te paso con una persona del equipo para seguir con esto."`).
- **The conversation status becomes `open`** and the handoff note, labels, notifier
  call and CRM note still happen, so the run is fully auditable.

Set `LLM_API_KEY` (and optionally `LLM_MODEL`, `LLM_PROVIDER`, `LLM_BASE_URL`) to get
real decisions and replies.

## Configuration

- **Template**: [`config/env.example`](config/env.example) documents every variable
  `agent_kit.config.Settings` understands. Copy it with `make env`; the harness keeps
  the template out of `.env` on purpose (see
  [ADR 0005](docs/adr/0005-env-template-outside-dotenv.md)).
- **Adapter selection**: one variable per port (`CRM_ADAPTER`, `ERP_ADAPTER`,
  `CALENDAR_ADAPTER`, `KB_ADAPTER`, `STORE_ADAPTER`, `QUEUE_ADAPTER`,
  `INBOX_ADAPTER`) plus one toggle per channel (`CHATWOOT_ENABLED`,
  `WHATSAPP_META_ENABLED`, `EMAIL_ENABLED`, `SMS_TWILIO_ENABLED`). `Settings`
  validates the pair (selected adapter ⇒ required credentials) at startup.
- **Business content**: `config/NEGOCIO.md` (the business file injected into the
  prompt), `config/skills/*.md` (Spanish procedures with YAML front matter and
  triggers), `config/knowledge/*.md` (knowledge base), `config/erp/*.yaml` (ERP
  catalogues and mappings), `config/permissions.yaml` (tool policy).

## Where to plug things in

- **Adapters**: implement the port protocol from `src/agent_kit/ports/`, live under
  `src/agent_kit/adapters/<port>/<name>/`, and are selected from
  `src/agent_kit/config.py`. The composition root (`src/agent_kit/composition.py`)
  builds the `Ports` container with `build_ports(settings)`, performs startup work in
  `prepare_ports(ports)` and returns `(Ports, AgentService)` from
  `build_runtime(settings)`; the API (`uvicorn agent_kit.gateway.main:app`) and the
  worker (`python -m agent_kit.worker`) both run from that container.
- **MCP servers**: `MCP_SERVERS` is a JSON list of
  `{name, transport, command?, args?, env?, url?, headers?}` entries; tools are
  registered as `<server>__<tool>` and matched by that name in
  `config/permissions.yaml`. Example servers: [docs/integrations.md](docs/integrations.md#external-mcp-servers).

## Documentation

| Document | Contents |
|---|---|
| [docs/architecture.md](docs/architecture.md) | Hexagonal layers, M4 map N1–N22 → modules, the six-node graph, Chatwoot handoff cycle, one message end to end, audit events |
| [docs/adr/](docs/adr/) | Five decision records (ports/adapters, six-node graph, Chatwoot apart, MCP behind hooks, env template outside `.env`) |
| [docs/channels.md](docs/channels.md) | Add a channel; Chatwoot WhatsApp, Meta Cloud API, Twilio, IMAP/SMTP setup |
| [docs/integrations.md](docs/integrations.md) | CRM/ERP/Calendar/KnowledgeBase ports, HubSpot, REST ERP mapping, Google Calendar, knowledge base, MCP servers, conformance suite |
| [docs/permissions.md](docs/permissions.md) | `config/permissions.yaml` schema, PRE/POST gating, approval flow, handoff, MCP tool names |
| [docs/observability.md](docs/observability.md) | AuditEvent types, where they are stored, LangSmith opt-in, admin audit endpoint |
| [docs/deployment.md](docs/deployment.md) | Compose stack, env → `.env`, production checklist, Postgres checkpointer, worker scaling, Chatwoot apart |
| [docs/video-walkthrough.md](docs/video-walkthrough.md) | The six script parts mapped to code and tests |

## Testing

`make test` runs the unit suite, the port conformance suite
(`tests/contract/suite.py`, reused by every adapter) and the end-to-end M7 trace in
`tests/integration/test_agent_conversation.py`. `make lint` (`ruff check .`) and
`make typecheck` (`mypy src`, strict) are the other two gates.

## Troubleshooting

- `make env` prints `.env already exists, leaving it untouched` — that is the
  documented behaviour; edit or move `.env` yourself.
- `ValueError: crm_adapter=hubspot requires hubspot_api_token` (or the equivalent for
  Chatwoot, REST ERP, Google Calendar, Meta, Twilio, email) — the selector and its
  credentials must be set together; `Settings` fails fast instead of falling back.
- Webhook answers `200` but nothing happens: channel payloads that fail the signature
  check are dropped on purpose (Meta and Twilio fail closed without their secret /
  auth token). Check `CHATWOOT_WEBHOOK_SECRET`, `META_APP_SECRET`,
  `TWILIO_WEBHOOK_URL`.
- `/admin/*` answers `404`: `ADMIN_API_TOKEN` is not set, so the admin API is hidden.
- A conversation is never answered by the agent: a human owns it (`status: open`); the
  worker skips and acks those batches with `{"skipped": "human_in_control"}`.
- Two workers on `QUEUE_ADAPTER=memory`: the in-memory queue and store are
  single-process. Use `memory` for local runs and `redis`/`postgres` when you scale.

## License

No license file is shipped with this repository yet; add one before distributing it
outside your organisation.
