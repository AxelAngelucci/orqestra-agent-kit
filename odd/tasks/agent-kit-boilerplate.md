# Feature: agent-kit boilerplate (multi-channel business agent)

Deployable boilerplate of the business agent shown in the video (IDEA-013): a LangGraph agent that
answers WhatsApp, email and SMS, qualifies leads, books appointments, updates the CRM, queries the
ERP, hands off to humans through an inbox (Chatwoot), and logs every step. Chatwoot is deployed
separately; the agent supports it or any other CRM/ERP/calendar behind ports.

## Specs

- **S1** (request): "a partir de toda la info tecnica que tenemos acá, creemos el bolerplatre para deployar el proyecto que voy a mostrar en cualquier empresa".
- **S2** (request): "chatwoot va a parte pero el agente debe soportar ese u otros crmas, erps, etc".
- **S3** (request): "debe ser limpio, documentado, y el codigo bien arquitecturado".
- **S4** (request): "no solo es para whasapp sino para otras fuentes tambien, como mail y sms".
- **S5** (request): "usa el mcp de context7 para lo que necesites".
- **S6** (attached `idea.md`, scope of the agent): "atender un negocio vía WhatsApp con manejo de logs, prospección de leads, agenda, CRM y ERP y LangChain (diagramado como Claude Code)". Pieces (idea.md §"Cómo se diagrama"): agent loop (contexto → decidir → herramienta → verificar → responder), `NEGOCIO.md` as CLAUDE.md, per-customer memory (checkpointer), tools/MCP, four subagents (prospector/calificador, agendador, consultor ERP, seguimiento), skills, hooks PRE/POST, permissions (auto vs human approval), logs/traces.
- **S7** (attached `guion.md`/`lienzo.html`, architecture map M4): nodes **N1** Cliente por WhatsApp · **N2** WhatsApp Business API (webhook; audio → transcripción, imagen → descripción) · **N3** Chatwoot (inbox + AgentBot) · **N4** Gateway + cola (firma, orden por conversación, agrupa ráfagas) · **N5** Contexto · **N6** Decidir · **N7** Herramienta · **N8** Verificar · **N9** Responder · **N10** NEGOCIO.md (tipo CLAUDE.md) · **N11** Memoria por cliente (checkpointer) · **N12** Prospector/calificador · **N13** Agendador · **N14** Consultor ERP · **N15** Seguimiento (24 h / 3 días / 7 días) · **N16** Skills · **N17** Herramientas/MCP (Agenda, CRM, ERP, RAG, Chatwoot) · **N18** Hook PRE · **N19** Hook POST · **N20** Permisos · **N21** Logs y trazas · **N22** Persona del equipo (bandeja: aprobación / derivación / toma de control). The Chatwoot state cycle pending (bot) → open (human) → pending, with handoff = `toggle_status open` + private note + labels, and "return to bot" = pending. Graph pseudocode (M6, corrected): six nodes `contexto, decidir, herramienta, verificar, responder, persona`; `START→contexto→decidir`; conditional `decidir → {usar_tool: herramienta, responder, derivar: persona}`; `herramienta→verificar`; conditional `verificar → {ok: responder, reintentar: decidir}`; `responder→END`, `persona→END`; `thread_id` = customer/conversation id.
- **S8** (user decisions, 2026-12-06): stack **Python (FastAPI + LangGraph)**; real channel adapters: **WhatsApp vía Chatwoot (AgentBot + signed webhook)**, **WhatsApp directo (Meta Cloud API)**, **Email (IMAP/SMTP with polling)**, **SMS (Twilio)**; real business integrations: **Google Calendar (agenda)**, **HubSpot (CRM)**, **ERP genérico REST (OpenAPI)**, all behind ports with in-memory adapters that run without credentials; deploy **Docker Compose con Postgres + Redis** (Chatwoot with its own compose).
- **S9** (request, added after T1/T2): "tambien deberiamos poder conectarle mcps". The agent can connect to external MCP servers (stdio and streamable HTTP) declared in configuration; their tools are registered in the same tools registry as native tools and go through the same PRE/POST hooks and permissions (matched by `server__tool` name). Disabled by default in `.env.example`; documented with an example server.

## Architecture contract (binding for all tasks)

Hexagonal (ports & adapters). Package `agent_kit` under `src/`, Python 3.12, `uv`, `ruff`, `pytest`, `pydantic-settings`. Identifiers in English; business content files (`config/NEGOCIO.md`, `config/skills/*.md`, `config/knowledge/*.md`) in Spanish (concesionaria example from the video). No adapter imports another adapter; only `agent_kit.domain`, `agent_kit.ports` and `agent_kit.config` are shared.

```
src/agent_kit/
  config.py                 # pydantic-settings Settings (env), adapter selection per port
  domain/                   # pure entities, no I/O: Channel, InboundMessage, OutboundMessage,
                            # ConversationRef, Contact, LeadQualification, Decision, ToolCallRecord,
                            # HandoffSummary, Approval, AuditEvent, BusinessProfile (NEGOCIO.md)
  ports/                    # Protocols (typing): ChannelGateway, Inbox, CRM, ERP, Calendar,
                            # KnowledgeBase, ConversationStore, Queue, AuditLog, ApprovalStore,
                            # Scheduler, Notifier
  agent/                    # state.py (Estado TypedDict), graph.py (6 nodes, S7), tools.py,
                            # hooks.py (PRE/POST), permissions.py, skills.py, service.py
  subagents/                # qualifier, scheduler, erp_consultant, follow_up
  observability/            # events.py, tracing.py (LangSmith optional + AuditLog sink)
  adapters/
    inbox/chatwoot/         # webhook HMAC verify, REST client, status cycle
    channels/{whatsapp_meta,email_imap,sms_twilio}/
    crm/{memory,chatwoot,hubspot}/
    erp/{memory,rest}/      calendar/{memory,google}/  kb/inmemory/
    store/{memory,postgres}/  queue/{memory,redis}/
  gateway/                  # FastAPI app: /webhooks/*, /health, /admin/*
  worker/                   # queue consumer → AgentService → outbound; follow-up scheduler loop
config/                     # NEGOCIO.md, skills/*.md, permissions.yaml, knowledge/*.md, erp/rest.example.yaml
deploy/                     # docker-compose.yml, Dockerfile, chatwoot/README.md (pointer, not vendored)
docs/                       # architecture.md, adr/, channels.md, integrations.md, permissions.md,
                            # observability.md, deployment.md, video-walkthrough.md
tests/                      # unit + port contract tests (conformance suite reused by every adapter)
```

Port shapes (exact names; workers may add keyword-only fields but not rename):
- `ChannelGateway`: `async parse_inbound(payload: bytes, headers: dict) -> InboundMessage | None` (returns None when the payload is not a new customer message), `async send(ref: ConversationRef, text: str) -> None`, `channel: Channel`.
- `Inbox` (Chatwoot-like, optional per deployment): `async set_status(ref, status: InboxStatus)` with `InboxStatus.PENDING|OPEN`, `async add_private_note(ref, text)`, `async add_labels(ref, labels: Sequence[str])`, `async notify_human(ref, summary: HandoffSummary)`.
- `CRM`: `async find_contact(phone_or_email) -> Contact | None`, `async upsert_contact(Contact) -> Contact`, `async set_stage(contact_id, stage)`, `async add_note(contact_id, text)`, `async set_next_step(contact_id, step, due)`.
- `ERP`: `async stock(product)`, `async price(product)`, `async order_status(order_id)`, `async balance(customer_id)`, `async create_quote(draft)`, `async create_order(draft)`.
- `Calendar`: `async free_slots(service, start, end) -> list[Slot]`, `async reserve(slot, contact) -> Booking`, `async reschedule(booking_id, new_slot)`, `async cancel(booking_id)`.
- `KnowledgeBase`: `async search(query, k=4) -> list[Snippet]`.
- `ConversationStore`: `get/upsert(ref)`, `append_history`, `list_conversations`.
- `Queue`: `async enqueue(ref, InboundMessage)`, `async dequeue_batch() -> list[(ref, list[InboundMessage])]` grouped per conversation (debounce window in settings), `ack`, `requeue`.
- `AuditLog`: `async record(AuditEvent)`; `ApprovalStore`: `create/get/decide`; `Scheduler`: `schedule(at, job: ScheduledJob)`, `due(now)`; `Notifier`: `async notify(recipient, text, link)`.

Agent: `Estado(TypedDict)` with at least `conversation: ConversationRef, messages: list, decision: Decision | None, qualification: LeadQualification | None, tool_call: ToolCallRecord | None, tool_result: dict | None, verification: dict | None, reply: str | None, handoff: HandoffSummary | None, iteration: int`. Node names exactly `contexto, decidir, herramienta, verificar, responder, persona`. Tool calls go through `hooks.run_pre(tool, args)` (schema validation + permission check → `Allowed` or `NeedsApproval(reason)` or `Blocked(reason)`) and `hooks.run_post(tool, args, result)` (audit + error detection). Permissions from `config/permissions.yaml`: `auto: [tool names]`, `approval_required: {tool: {param: value_threshold}}`; `NeedsApproval` → the graph routes to `persona` (handoff) and the approval is stored for `/admin/approvals/{id}/approve|reject`.

## Tasks

| ID | Specs | Route | Commit |
|---|---|---|---|
| T1 Scaffolding: pyproject (uv), ruff/pytest config, `config.py` Settings, `.env.example`, Dockerfile, `deploy/docker-compose.yml` (api, worker, postgres, redis), Makefile, README skeleton, `.gitignore` | S1, S8 | worker `gentle-ai-worker` | pending |
| T2 Domain + ports + contract-test suite (`domain/`, `ports/`, `tests/contract/`) | S2, S4, S6, S7 | worker `gentle-ai-worker` (same unit as T1) | pending |
| T3 Agent core: state, 6-node graph, decision structured output, tools registry (native + **MCP tools via `langchain-mcp-adapters`**, S9), hooks PRE/POST, permissions, skills + NEGOCIO.md loaders, audit events, `AgentService` | S3, S6, S7, S9 | worker `gentle-ai-worker` | pending |
| T4 Subagents: qualifier, scheduler, erp_consultant, follow_up + their skills | S6, S7 | worker `gentle-ai-worker` (same unit as T3) | pending |
| T5 Channels & inbox: Chatwoot (HMAC webhook, REST, pending/open cycle), Meta Cloud API, Twilio SMS, IMAP/SMTP email; FastAPI gateway (`/webhooks/*`, `/health`, `/admin/*`); queue memory + Redis; worker runtime | S2, S4, S7, S8 | worker `gentle-ai-worker` | pending |
| T6 Business integrations: CRM (memory, Chatwoot, HubSpot), ERP (memory demo, REST mapping), Calendar (memory, Google), KnowledgeBase (in-memory RAG), stores (memory, Postgres), Scheduler + follow-up worker | S2, S6, S8 | worker `gentle-ai-worker` | pending |
| T7 Docs & business content: README, docs/* (architecture map N1–N22 → code, ADRs, extending channels/integrations, permissions, observability, deployment incl. Chatwoot aparte, video walkthrough), `config/` content in Spanish | S3, S5, S7 | worker `gentle-ai-worker` | pending |
| T8 Final verification inline: full pytest, ruff, mypy, `docker compose config`, smoke run with in-memory adapters | S1–S8 | parent inline + `gentle-ai-verify` for T3 (item 2) and T5 (item 2) | pending |

## Log

- L1 (2026-12-06, user): "este es el guion de un video que estoy por subir pero me gustaria que a partir de toda la info tecnica que tenemos acá, creemos el bolerplatre para deployar el proyecto que voy a mostrar en cualquier empresa, chatwoot va a parte pero el agente debe soportar ese u otros crm, erps, etc, creemos ese proyecto, debe ser limpio, documentado, y el codigo bien arquitecturado, usa el mcp de context7 para lo que necesites, no solo es para whasapp sino para otras fuentes tambien, como mail y sms". Attached: `videos/2026-12-03-agente-whatsapp-langchain.zip` (guion.md, idea.md, validacion.md, lienzo.html).
- L2 (2026-12-06, user): "tambien hay un archivo llamado lienzo.html donde esta diagramado". Read: M1–M9 designer notes, N1–N22, 33 labelled arrows, M6 pseudocode (corrected), M7/M8 traces.
- L3 (2026-12-06, decisions via question): Python (FastAPI + LangGraph); channels Chatwoot WhatsApp, Meta Cloud API, IMAP/SMTP email, Twilio SMS; integrations Google Calendar, HubSpot, ERP REST; Docker Compose con Postgres + Redis.
- L4 (2026-12-06, environment): `agent_kit` was empty (only `.atl` tool cache), not a git repo; Python 3.12 + uv 0.11, pnpm, Docker 29 available. Initialized git on `feat/agent-kit-boilerplate`.
- L5 (2026-12-06, user): "el codigo escrito en ingles". Confirms the contract: code, comments, docstrings, tests and docs in English; only business content files (`config/NEGOCIO.md`, `config/skills/*.md`, `config/knowledge/*.md`) stay in Spanish.
- L6 (2026-12-06, user): "tambien deberiamos poder conectarle mcps" → S9; added to T3 scope before T3 started. Reopened: none (T1/T2 unaffected).
- L7 (2026-12-06, T1/T2 worker result): 105 tests, ruff, mypy and `docker compose config` green. `.env.example` write was refused by the safety policy as a sensitive path; content with placeholders only supplied in the report; parent asked the user how to proceed (see L8).
- L8 (2026-12-06, user): chose "A) Crear .env.example con placeholders", but the harness safety policy also blocks the parent from writing any `.env*` path. User then chose "A) config/env.example + make env": template lives in `config/env.example` with placeholders only (incl. `MCP_SERVERS=[]` for S9) and `make env` copies it to `.env`. Commit T1+T2: fc97862.
- L9 (2026-12-06, evidence): T1+T2 fc97862, 3a7566c · T5b 48553e0 · T5a c7c0032 · T6 2936130 · T3+T4 7a2cce8 · T8a composition 178c7f5 · T3 corrections f222361 · T5 corrections a1759fd · T7 docs ad3c17d. Independent verification (gentle-ai-verify, risk item 2): permission guard PASS with 3 hardening gaps + 1 medium defect (rejected approval skipped the inbox handoff) → fixed f222361; webhook authenticity PASS with strict-timestamp recommendation → fixed a1759fd. Final checks: 629 passed / 8 skipped (TEST_POSTGRES_DSN, TEST_REDIS_URL unset; Docker daemon down), ruff, mypy, `docker compose config` OK; worker smoke run OK. Not run: live Postgres/Redis adapters, live HubSpot/Google/Meta/Twilio/Chatwoot (respx fakes only), OpenAI embeddings path.
- L10 (2026-12-06, S10): "agregale una skill para personas no tecnicas, que cuando abran el proyecto con algun agente de codigo como claude, te haga un repaso por la configuracion y te vaya pidiendo los datos de la empresa, con cada version que saquemos, esa skill se debe mantener actualizada". Skill at `.agents/skills/setup-business/` (SKILL.md + `references/questionnaire.md`, one question per setting) with a pointer in `.claude/skills/` for Claude Code; sync test `tests/unit/test_setup_skill_sync.py` found `KB_ADAPTER` uncovered on its first run and now enforces env.example ↔ Settings ↔ questionnaire consistency; maintenance rule in `docs/deployment.md` and README section "Not a developer? Guided setup". Checks: 633 passed / 8 skipped, ruff, mypy. Commit d39517c.
- L11 (2026-12-06): README reescrito en español con la paleta y el wordmark de orqestra (`C:\Users\Axel\agencia-ia\public\assets\orqestra-wordmark.png`); cuatro diagramas hechos con la skill diagram-design (bucle del agente, ciclo Chatwoot, recorrido de un mensaje, despliegue) como fuentes HTML en `docs/diagrams/` y PNG en `docs/img/` rasterizados con Chrome (1600 px). Por pedido del usuario se descartaron la portada y el mapa tipo banner.
- L12 (2026-12-07, follow-up requests after first delivery, queued in order): (a) knowledge base loads PDF, Word, Excel, CSV/TSV, JSON/JSONL and prints a load report — commit 74e5645; (b) agent availability schedule (always / outside business hours / business hours, handoff or silent, BUSINESS_TIMEZONE) — commit dc28850, integration trace pinned to a fixed clock; (c) all system prompts centralized in `prompts/` (in progress); (d) human persona with natural handoff phrases, honest when asked (user chose option A); (e) ERP optional: none, Excel/CSV, Google Sheets, REST. Slice boundary: commits 74e5645 and dc28850 are reviewable units of ~1.8k and ~1.9k lines each (docs + tests included); publish as separate commits on main.
- L13 (2026-12-07): follow-up queue delivered: prompts/ 016167b · persona 92a32de · ERP optional (commit below). Checks: 849 passed / 8 skipped, ruff, mypy clean. Published to main by fast-forward on user request.
- L14 (2026-12-07, user): "ahora ayudame a planificar los guardrails" → plan shown (9 existing, 8 missing/partial); user chose "Hacer las tres olas seguidas" and "todas las olas seguidas pero me gustaria que todos los guardrails esten en un directorio centralizado del proyecto". **S11**: every guardrail lives in `src/agent_kit/guardrails/` (base contract, registry/pipeline at inbound / model / tool / outbound points, subpackages inbound, model, content, outbound, data, ops, evals) with business values in `config/guardrails.yaml` (limits configurable with defaults, no team notification on limit by default), each decision audited as a `guardrail` event; existing scattered rules (availability schedule, permissions, loop cap, human-in-control) move or register without behaviour change. Three sequential units: wave 1 (cost/abuse limits, model resilience, abuse/off-topic content), wave 2 (prices-from-ERP rule, PII masking/retention, dead-letter/alerts/health, prompt-injection tests), wave 3 (golden conversations, red-team cases, weekly handoff review script).
- L15 (2026-12-07, user): "tambien los guardrails existentes deberian pasar a esa estructura" → wave 1 scope extended: webhook authenticity, admin token check, loop cap, reply honesty check, no-ERP escalation rule, availability, human-in-control and permissions all become guardrails in `guardrails/` (decision logic there; original modules only call them); docs/guardrails.md lists the complete index.
- L16 (2026-12-07, S11 delivered): guardrails package ac7d08d (wave 1 + migration of every existing guardrail + diagram) · f960ae3 (wave 2: ERP-only prices, PII masking, retention, dead letters, alerts, injection tests, model review) · wave 3 commit: evals lane (14 golden/red-team cases, `make evals`), handoff review report with the five KPIs, real retention pruning and cross-process worker heartbeat. Checks: 1092 passed / 11 skipped (Postgres/Redis gated), ruff, mypy clean.
