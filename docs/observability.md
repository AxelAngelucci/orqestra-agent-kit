# Observability

Two independent trails: the **audit log** (always on, structured, per conversation) and
**LangSmith tracing** (opt-in, off by default).

## AuditEvent

`src/agent_kit/domain/audit.py`:

```python
@dataclass(frozen=True, slots=True)
class AuditEvent:
    id: str
    conversation: ConversationRef
    type: AuditEventType
    data: dict[str, Any] = field(default_factory=dict)
    at: datetime = ...  # UTC
    duration_ms: int | None = None
```

Eight types (`AuditEventType`):

| Type | `data` | Emitted by |
|---|---|---|
| `message` | `direction` (`in`/`out`), `text`, plus `message_id`, `sender_id`, `received_at`, `attachments` for inbound | `AgentService.handle_batch`, `_finish`, `_deliver` |
| `decision` | `action`, `reasoning`, `tool`, `tool_args`, `delegate`; `skip_event` adds `skipped`, `what`, `reason` | `node_decidir`, `handle_job` |
| `tool_call` | `tool`, `args`, `status`, `error`, `result` (only for `ok`), and `duration_ms` = latency | `Hooks.run_post` |
| `latency` | `node` | `AuditRecorder.measure`, once per graph node |
| `error` | `error`, `where`, optional `code` (`invalid_tool_result`, `tool_blocked`, `approval_rejected`, `approval_failed`, `reminder_missing_text`) | hooks, `node_verificar`, `node_herramienta`, `resume_approval`, `handle_job` |
| `handoff` | `who`, `wants`, `stage_and_score`, `labels`, `suggested_next_step` | `node_persona`, and `resume_approval` when an approval is rejected or the approved call fails |
| `approval` | `approval_id`, `tool`, `args`, `status`, `decided_by` | `node_herramienta`, `resume_approval` |
| `guardrail` | exactly `guardrail`, `action`, `reason`, `severity`, plus the fields of the rule when it has its own (dead letter `attempts`, error alert `count`, the worker heartbeat snapshot) | `GuardrailPipeline.record` (every stage), the worker duties and `ops/health.py` |

Nodes never build events by hand: they call the builders in
`src/agent_kit/observability/events.py` (`message_event`, `decision_event`,
`tool_call_event`, `latency_event`, `error_event`, `handoff_event`, `skip_event`,
`approval_event`), so a given type always carries the same fields.

The worker also audits on its own: a skipped batch is a `message` event with
`{"skipped": "human_in_control", "count": n}`, a failed batch or job is an `error` event
with `{"error": ..., "count": n}` or `{"error": ..., "job": id}`, the heartbeat is a
`guardrail` event with `{"guardrail": "worker_health", "reason": "tick"…}`, and the
notifier records a `handoff` event whose synthetic conversation has
`channel_account_id="notifier"` and the recipient as `customer_id`.

## The recorder

`AuditRecorder` (`observability/recorder.py`) is the only object the agent uses to emit:

- `record(event)` appends to the run buffer **and** awaits `ports.audit.record(event)`.
- `measure(conversation=…, node=…)` is an async context manager that records a `latency`
  event and, when the block raises, an `error` event first.
- `child()` returns a recorder with its own buffer; `AgentService` creates one per
  `handle_batch` / `handle_job` / `resume_approval` and installs it in a
  `contextvars.ContextVar`, so concurrent conversations never mix trails. The buffer is
  what `HandleResult.events` returns.

## Where events are stored

`AuditLog` is a port; selection follows `STORE_ADAPTER`.

| `STORE_ADAPTER` | Adapter | Storage | Read API |
|---|---|---|---|
| `memory` | `MemoryAuditLog` | `self.events: list[AuditEvent]` | `.events`, `query(conversation=…, event_type=…)`, `for_conversation(...)`, `read_since(moment, event_type=None)` |
| `postgres` | `PostgresAuditLog` | table `audit_events` (`id`, `conversation_key`, `channel`, `channel_account_id`, `customer_id`, `inbox_conversation_id`, `type`, `data` JSONB, `at`, `duration_ms`) | `for_conversation(conversation, event_type=None)`, `read_since(moment, event_type=None)` |

The table is created by `PostgresDatabase.create_tables()` during `prepare_ports`, is
indexed on `conversation_key`, `type` and `at`, and is append-only except for the
retention prune, which is the only code that deletes a row (`delete_older_than`).

## Admin audit endpoint

```bash
curl https://agent.example.com/admin/conversations/whatsapp:1:+5491155500000/audit \
  -H "Authorization: Bearer $ADMIN_API_TOKEN"
```

```json
{"conversation": "whatsapp:1:+5491155500000", "supported": true, "events": [
  {"id": "…", "type": "message", "data": {"direction": "in", "text": "hola"}, "at": "…", "duration_ms": null}
]}
```

- Requires `Authorization: Bearer <ADMIN_API_TOKEN>`; the whole `/admin` surface answers
  `404 admin API is disabled` when `ADMIN_API_TOKEN` is unset and `401` for a wrong token.
- The endpoint uses the adapter's `events_for(key)` reader when it exists, and otherwise
  falls back to an in-memory `events` list. Current adapters: `MemoryAuditLog` exposes
  `events` (so `supported: true`), `PostgresAuditLog` exposes `for_conversation(...)`
  but not `events_for`, so with `STORE_ADAPTER=postgres` the endpoint answers
  `{"supported": false, "events": []}`. Use `for_conversation` from a script (or the
  database) until the reader is aligned.

## Personal data: masked outside, real in the audit log

The audit log is the system of record and keeps the real values. What leaves the process
is masked by `agent_kit.guardrails.data.pii_masking.mask_pii`, which compiles the
`pii_patterns` list from `config/guardrails.yaml` (phones, emails, DNI and CUIT by
default) and replaces each match with `***`.

- **Logs.** `PIIMaskingFilter` rewrites `record.msg` and `record.args`; the worker
  installs it at startup (`install_pii_masking(patterns)`, from `Worker.run_forever`) and
  the gateway does the same in its lifespan. A line like
  `contacto ada@example.com` reaches the handler as `contacto ***`.
- **External tracing.** `observability/tracing.py::mask_trace_text(text)` is the single
  masking entry point for the text an exporter hands to LangSmith; it calls the same
  helper, so the patterns are shared.
- **Not masked:** the `audit_events` rows and the stored transcripts. A person reading
  the admin audit endpoint sees the real conversation, which is what an incident review
  needs.

## Retention

`retention_days` (365 by default) is a data guardrail: the worker runs
`RetentionPruner.prune(now)` once a day, deleting audit events and transcripts older than
the cutoff. It uses the optional `delete_older_than(cutoff)` capability of a sink, and
both store families implement it:

| Sink | What `delete_older_than(cutoff)` removes | Returns |
|---|---|---|
| `MemoryAuditLog` | the events recorded before `cutoff` | the number of events |
| `MemoryConversationStore` | the conversations whose `updated_at` is before `cutoff`, transcripts included | the number of conversations |
| `PostgresAuditLog` | `DELETE FROM audit_events WHERE at < cutoff` | the number of rows |
| `PostgresConversationStore` | the messages and then the conversations with `updated_at < cutoff`, in one transaction | the number of conversations |

The log line `retention pruned audit=… transcripts=… skipped=…` reports what happened; a
sink without the capability (an in-test double, a custom adapter) is named in `skipped`
instead of failing the prune. A failed prune is logged and retried on the next tick; it
never blocks the tick.

## The handoff review

What the audit log knows about the human side, as a text report:

```bash
uv run python -m agent_kit.guardrails.evals.review --days 7
```

```
Handoff review — last 7 days (since 2026-11-30T04:27:23+00:00)

Handoffs: 12
  requested      5
  rate_limit     3
  abuse          2
  erp_availability 2

Top customers (up to 5):
  +5491155500000  3

Video KPIs:
  first response: 41.5 s on average over 8 conversations
  unanswered outside hours: 2
  leads waiting for a follow-up: 4
  appointments kept: 3 of 5 reserved
  conversion proxy (quote/closed stage): 2 conversations
```

Every number is derived from the events of the window (`--days`, 7 by default) and
nothing else — the review reads the sink with `read_since` and computes in memory:

| Section | How it is derived |
|---|---|
| Handoffs by reason | `handoff` events, grouped by `data.labels[1]` (`prompt_injection` → `injection`, `erp_unavailable` → `erp_availability`, `approval_*` → `approval`, the availability label → `availability`) |
| Top customers | the same events, by `conversation.customer_id`; the synthetic conversations of the notifier (`channel_account_id: notifier`) and of the worker (`channel_account_id: worker`) are left out |
| First response time | per conversation, the time between the first inbound `message` and the first outbound one after it, averaged |
| Unanswered outside hours | inbound messages followed by a `decision` event with `what: team_hours` and no outbound reply afterwards (the availability rule took them) |
| Leads waiting for a follow-up | conversations whose last message is inbound and that never reached a `handoff` event |
| Appointments kept | successful `calendar_reserve` calls by `booking_id`, minus successful `calendar_cancel` calls |
| Conversion proxy | conversations with a successful `erp_create_quote`/`erp_create_order`, or a `crm_set_stage` to `quote`/`closed`/`won`/`ganado`/`cerrado` |

With `STORE_ADAPTER=postgres` the report reads `audit_events` from the database; with the
memory adapter it reports an empty window (the in-memory log dies with the process).

## Logs

- `python -m agent_kit.worker` configures `logging.basicConfig` with
  `level=$LOG_LEVEL` (default `INFO`) and the format
  `%(asctime)s %(levelname)s %(name)s %(message)s`; startup logs `worker started`, each
  productive tick logs `worker tick batches=… jobs=… emails=…`, and skips log
  `skipping batch: a human owns <key>`.
- The gateway logs `gateway ready channels=… queue=…` on startup and
  `could not parse a <channel> webhook payload` (with traceback) when a channel payload
  raises instead of returning `None`.
- `LoggingNotifier` logs `notification to <recipient>: <text> (<link>)` and mirrors it into
  the audit log.

## LangSmith (opt-in)

Tracing stays off unless a deployment asks for it **and** provides a key:

```bash
LANGSMITH_TRACING=true
LANGSMITH_API_KEY=lsv2_...
LANGSMITH_PROJECT=agent-kit
LANGSMITH_ENDPOINT=https://api.smith.langchain.com
```

`observability/tracing.py::configure_tracing(settings)` returns `False` and touches
nothing when either condition is missing; otherwise it sets the variables LangChain reads
itself (`LANGCHAIN_TRACING_V2=true`, `LANGCHAIN_PROJECT`, `LANGCHAIN_ENDPOINT`,
`LANGCHAIN_API_KEY`) and returns `True`. `tracing_enabled()` reports whether the process is
currently tracing. Nothing here sends data on its own, which keeps the boilerplate from
phoning home by accident.

## Health

`GET /health` is the cheap liveness/readiness probe the compose stack and a load balancer
can use:

```json
{
  "status": "ok",
  "adapters": {"crm": "memory", "erp": "memory", "calendar": "memory", "knowledge": "memory",
               "store": "memory", "queue": "memory", "inbox": "none"},
  "channels": [],
  "queue": {"depth": null, "debounce_seconds": 8.0, "batch_size": 20},
  "worker": {"last_tick_at": "2026-01-15T12:00:00+00:00",
             "last_error_at": "2026-01-15T11:59:00+00:00", "dead_letters": 0},
  "worker_source": "process",
  "agent_service": true
}
```

`queue.depth` is reported only when the queue adapter exposes a `depth` capability
(coroutine or integer attribute); otherwise it is `null`.

`worker` is the heartbeat of `guardrails/ops/health.py::WorkerHealth`, published twice:

- **in process** — the worker records every tick, every failed batch or job and every
  dead letter in the shared object, and `build_app(..., health=WorkerHealth())` injects a
  fresh one in tests;
- **in the audit log** — the worker persists the same snapshot as a `guardrail` event
  with `guardrail: "worker_health"`, every `heartbeat_seconds` (30 s by default) and
  immediately on an error (`reason: error`) or a dead letter (`reason: dead_letter`), so
  the trail shows when the worker was alive and what it was doing.

`worker_source` says where the reported snapshot came from. A heartbeat updated less than
`HEARTBEAT_STALE_AFTER` (two minutes) ago is trusted (`process`); otherwise `/health`
reads the last persisted one inside a one-hour lookback (`audit`), which is what makes the
probe useful in the compose topology, where the API and the worker are separate
processes. Without a stored snapshot either, the in-process view is reported as it stands
(`process`). A Postgres audit log needs the `audit_events.at` index for that read, which
the schema declares.
`agent_service` reports whether the process finished wiring `build_runtime` (the FastAPI
lifespan does that).
