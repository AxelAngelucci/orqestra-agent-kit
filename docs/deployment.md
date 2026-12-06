# Deployment

Two processes, two backing services, one image. Chatwoot, if you use it, is a third
deployment of its own.

```
docker compose -f deploy/docker-compose.yml up --build -d
```

## The compose stack

`deploy/docker-compose.yml` (`make compose-up` / `make compose-down`):

| Service | Command | Notes |
|---|---|---|
| `api` | `uvicorn agent_kit.gateway.main:app --host 0.0.0.0 --port 8000` | Publishes `${API_PORT:-8000}:8000`; the FastAPI lifespan awaits `build_runtime`, which wires the ports, loads MCP tools and builds the `AgentService` |
| `worker` | `python -m agent_kit.worker` | Drains the queue, runs due jobs, polls email; stops gracefully on `SIGTERM`/`SIGINT` between ticks |
| `postgres` | `postgres:16-alpine` | Volume `postgres-data`, `pg_isready` healthcheck, credentials from `POSTGRES_USER`/`POSTGRES_PASSWORD`/`POSTGRES_DB` |
| `redis` | `redis:7-alpine` with `--appendonly yes` | Volume `redis-data`, `redis-cli ping` healthcheck |

Both application services share one build (`..`, `Dockerfile`), wait for `postgres` and
`redis` to be healthy, restart `unless-stopped`, and read `../.env` with
`required: false` — so the stack starts even before `make env` has been run, using the
credential-free defaults from `agent_kit.config`.

The image is a single `python:3.12-slim` with `uv` copied from
`ghcr.io/astral-sh/uv:0.11`; dependencies are installed from `uv.lock` in their own layer,
the app runs as the non-root user `app` (uid/gid 10001) and only the command differs
between the two services. `EXPOSE 8000` is the only port the image declares.

## Configuration: `config/env.example` → `.env`

```bash
make env     # cp config/env.example .env   (never overwrites an existing .env)
```

The template at [`config/env.example`](../config/env.example) documents every variable
`Settings` understands; keep the file out of version control (`.gitignore` ignores `.env`
and `.env.*`). A deployment that injects plain environment variables (Kubernetes, ECS, a
systemd unit) does not need `.env` at all — see
[ADR 0005](adr/0005-env-template-outside-dotenv.md) for why the template is not
`.env.example`.

Two factory variables override the wiring without touching the image:

| Variable | Default | Purpose |
|---|---|---|
| `AGENT_KIT_AGENT_SERVICE_FACTORY` | `agent_kit.composition:build_runtime` | Runtime factory called with `Settings`; returns `(ports, agent_service)` and may be a coroutine (the default awaits `create_tables()` and the MCP tools) |
| `AGENT_KIT_PORTS_FACTORY` | `agent_kit.composition:build_ports` | Ports factory for the older shape: called with `(settings, ports)` and returns only the agent service |

### Keep the guided setup skill in sync

Every release must keep `.agents/skills/setup-business/` (the guided setup for
non-technical users) aligned with the configuration surface. The rule is enforced by
`tests/unit/test_setup_skill_sync.py`: each variable in `config/env.example` has to
appear in `references/questionnaire.md`, each `Settings` field needs an
`config/env.example` entry, and the questionnaire may only name variables that exist.
When you add or rename a setting, update `config/env.example` and the questionnaire in
the same change and bump the skill's `metadata.version`.

## Postgres and the checkpointer

- `STORE_ADAPTER=postgres` selects `PostgresConversationStore`, `PostgresAuditLog`,
  `PostgresApprovalStore` and `PostgresScheduler` over one shared `PostgresDatabase`;
  `prepare_ports` calls its `create_tables()` once (idempotent, safe from both processes
  at boot) and logs `postgres tables ready`.
- The LangGraph checkpointer is opened separately: `build_runtime` enters
  `agent/graph.py::postgres_checkpointer(settings)`, which runs
  `AsyncPostgresSaver.from_conn_string(POSTGRES_DSN)` and calls `setup()` once, creating
  `checkpoint_migrations`, `checkpoints`, `checkpoint_blobs` and `checkpoint_writes`.
  LangGraph documents `setup()` as a required first step for the Postgres checkpointer;
  the tables live in the first schema of the connection's `search_path`. The saver owns a
  connection, so it stays open for the life of the service and `aclose_runtime` closes it
  on shutdown.
- Two table sets are therefore in play: the agent's own tables (conversations,
  conversation_messages, audit_events, approvals, scheduled_jobs) and LangGraph's four.
- `POSTGRES_DSN` defaults to `postgresql+asyncpg://agent_kit:agent_kit@postgres:5432/agent_kit`,
  which matches the compose service name.

## Scaling the worker

- `QUEUE_ADAPTER=redis` is what makes more than one worker correct. The Redis queue keeps
  `messages:<key>` lists, a `pending` sorted set scored by the oldest pending message
  (the debounce window is a score cutoff), a `refs` hash and `inflight:<key>` lists, and
  claims a conversation with `SET NX PX` on `claim:<key>` before moving messages to the
  in-flight list — the claim, read and trim run as one Lua script, so two workers can
  never be handed the same conversation.
- The claim carries a TTL (default 120 s), so a crashed worker releases its conversation
  instead of blocking it forever. `ack` drops the in-flight batch; `requeue` puts the
  messages back at the front.
- `QUEUE_DEBOUNCE_SECONDS` (8 s) and `QUEUE_BATCH_SIZE` (20) bound how a burst from one
  customer becomes one agent run.
- `QUEUE_ADAPTER=memory` and `STORE_ADAPTER=memory` are single-process: fine for local
  runs and the test suite, not for two workers. Scale out with `redis` + `postgres`.

## Production checklist

1. **Secrets** — set `ADMIN_API_TOKEN`, `LLM_API_KEY`, and only the credentials of the
   adapters you actually enabled (`CHATWOOT_API_TOKEN` + `CHATWOOT_WEBHOOK_SECRET`,
   `META_ACCESS_TOKEN` + `META_APP_SECRET` + `META_VERIFY_TOKEN`,
   `TWILIO_AUTH_TOKEN`, `IMAP_PASSWORD`/`SMTP_PASSWORD`, `HUBSPOT_API_TOKEN`,
   `ERP_API_KEY`). Never commit them; keep them in the platform's secret store.
2. **Admin API** — leave it hidden by not setting `ADMIN_API_TOKEN`, or set a long random
   value: `/admin/*` requires `Authorization: Bearer <token>` and answers `404` when no
   token is configured. Approvals are decided only through it.
3. **Public webhook URLs** — the agent must be reachable over HTTPS at a stable host:
   - Chatwoot AgentBot `outgoing_url` → `https://<host>/webhooks/whatsapp`
   - Meta callback URL → `https://<host>/webhooks/whatsapp` (verify token = `META_VERIFY_TOKEN`)
   - Twilio messaging webhook → `TWILIO_WEBHOOK_URL`, and that variable must be that exact
     public URL because Twilio signs it
   - Email needs no inbound URL; the worker polls
4. **Persistence** — `STORE_ADAPTER=postgres` and `QUEUE_ADAPTER=redis` with real
   `POSTGRES_DSN`/`REDIS_URL`, backups for the Postgres volume, and `POSTGRES_USER`/
   `POSTGRES_PASSWORD` changed from the compose defaults.
5. **Runtime** — `APP_ENV=production`, `LOG_LEVEL=INFO`, TLS terminated in front of the
   `api` service, one `worker` replica per Redis-claimed conversation budget (start with
   one, watch `queue.depth` from `/health`).
6. **Business content** — review `config/NEGOCIO.md`, `config/skills/*.md`,
   `config/knowledge/*.md` and `config/permissions.yaml` before going live; they are the
   agent's entire knowledge and policy.
7. **Verification** — `docker compose -f deploy/docker-compose.yml config` (syntax),
   `make test`, `make lint`, `make typecheck`, then `make compose-up` and
   `curl https://<host>/health`.

## Chatwoot, deployed apart

Chatwoot is **not** part of this compose file. Deploy it as its own project (its official
compose file and documentation), then connect the two:

- Chatwoot needs to reach `https://<agent-host>/webhooks/whatsapp` (public URL, or a shared
  Docker network with an internal hostname if both live on the same host).
- The agent needs `CHATWOOT_BASE_URL`, `CHATWOOT_ACCOUNT_ID`, `CHATWOOT_API_TOKEN`,
  `CHATWOOT_WEBHOOK_SECRET`, plus `CHATWOOT_ENABLED=true` and `INBOX_ADAPTER=chatwoot`.
- A deployment serves one WhatsApp gateway: don't enable `CHATWOOT_ENABLED` and
  `WHATSAPP_META_ENABLED` together.

Full AgentBot configuration and the `pending`/`open` behaviour:
[`deploy/chatwoot/README.md`](../deploy/chatwoot/README.md).

## Current wiring gaps

Tracked here so nobody debugs a 404 on a fresh clone:

- `Makefile` (`run-api`) and the `api` service command in `deploy/docker-compose.yml`
  still name `agent_kit.gateway.app:app`. That module exposes `build_app(...)` and no
  module-level `app`, so both must point at the process entry point
  `agent_kit.gateway.main:app` — which is what `Dockerfile`'s `CMD` already runs.
- The admin audit endpoint answers `supported: false` with `STORE_ADAPTER=postgres`
  (see [observability.md](observability.md)).
