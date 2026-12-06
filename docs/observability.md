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

Seven types (`AuditEventType`):

| Type | `data` | Emitted by |
|---|---|---|
| `message` | `direction` (`in`/`out`), `text`, plus `message_id`, `sender_id`, `received_at`, `attachments` for inbound | `AgentService.handle_batch`, `_finish`, `_deliver` |
| `decision` | `action`, `reasoning`, `tool`, `tool_args`, `delegate`; `skip_event` adds `skipped`, `what`, `reason` | `node_decidir`, `handle_job` |
| `tool_call` | `tool`, `args`, `status`, `error`, `result` (only for `ok`), and `duration_ms` = latency | `Hooks.run_post` |
| `latency` | `node` | `AuditRecorder.measure`, once per graph node |
| `error` | `error`, `where`, optional `code` (`invalid_tool_result`, `tool_blocked`, `approval_rejected`, `approval_failed`, `reminder_missing_text`) | hooks, `node_verificar`, `node_herramienta`, `resume_approval`, `handle_job` |
| `handoff` | `who`, `wants`, `stage_and_score`, `labels`, `suggested_next_step` | `node_persona`, and `resume_approval` when an approval is rejected or the approved call fails |
| `approval` | `approval_id`, `tool`, `args`, `status`, `decided_by` | `node_herramienta`, `resume_approval` |

Nodes never build events by hand: they call the builders in
`src/agent_kit/observability/events.py` (`message_event`, `decision_event`,
`tool_call_event`, `latency_event`, `error_event`, `handoff_event`, `skip_event`,
`approval_event`), so a given type always carries the same fields.

The worker also audits on its own: a skipped batch is a `message` event with
`{"skipped": "human_in_control", "count": n}`, a failed batch or job is an `error` event
with `{"error": ..., "count": n}` or `{"error": ..., "job": id}`, and the notifier records
a `handoff` event whose synthetic conversation has `channel_account_id="notifier"` and
the recipient as `customer_id`.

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
| `memory` | `MemoryAuditLog` | `self.events: list[AuditEvent]` | `.events`, `query(conversation=…, event_type=…)`, `for_conversation(...)` |
| `postgres` | `PostgresAuditLog` | table `audit_events` (`id`, `conversation_key`, `channel`, `channel_account_id`, `customer_id`, `inbox_conversation_id`, `type`, `data` JSONB, `at`, `duration_ms`) | `for_conversation(conversation, event_type=None)` |

The table is created by `PostgresDatabase.create_tables()` during `prepare_ports`, is
indexed on `conversation_key` and `type`, and is append-only: nothing in the application
updates or deletes an audit row.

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
  "agent_service": true
}
```

`queue.depth` is reported only when the queue adapter exposes a `depth` capability
(coroutine or integer attribute); otherwise it is `null`. `agent_service` reports whether
the process finished wiring `build_runtime` (the FastAPI lifespan does that).
