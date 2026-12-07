# Guardrails

Every rule that protects the agent — cost, abuse, availability, permissions, honesty,
quality — lives in one package, `src/agent_kit/guardrails/`, and runs at one of four
points of the loop. Each decision is a small dataclass and each one is audited. The
business values (limits, blocked contacts, keyword lists) live in
`config/guardrails.yaml`, so tuning a rule never means touching Python.

![Cómo funcionan los guardrails](../img/guardrails.png)

## The package

| Module | What it owns |
|---|---|
| `base.py` | `Guardrail` protocol (`name` + `async evaluate`), `GuardrailDecision` (`action`, `reason`, `severity`, optional `modified`), the `permit` / `block` / `handoff` / `modify` builders, `guardrail_event` |
| `context.py` | `GuardrailContext`: the frozen snapshot of one turn a rule judges (conversation, inbound batch, stored history, business profile, settings, status, reply, tool, model counters) |
| `registry.py` | `GuardrailPipeline` (four stages, registration order, stop at the first `block`/`handoff`, audit of every decision) and `GuardrailOutcome` |
| `loader.py` | `GuardrailsConfig`, the pydantic model of `config/guardrails.yaml`; its defaults are exactly the shipped file |
| `factory.py` | `build_guardrail_pipeline`: which guardrail runs at which stage, in which order |
| `inbound/` | Rules checked before the graph runs (authenticity, blocked contacts, human in control, rate limits, availability) |
| `content/` | The keyword lists shared by the content rules (`abuse`, `off_topic`, `honesty`, `erp_availability`) |
| `model/` | The loop cap constant and the resilience guard around every model call |
| `tool/` | The permission policy guardrail and the ERP coverage rule |
| `outbound/` | Rules applied to the reply before it is stored or sent (honesty, length) |
| `ops/` | Operator rules and worker duties: the admin bearer token, the dead-letter budget, the error-rate alert and the worker heartbeat |
| `data/` | What leaves the process: PII masking for logs and traces, and the retention window |
| `evals/` | Evaluation: the case format (`cases.py`), the offline run of every case through `AgentService` (`runner.py`, `harness.py`), the CLI and the weekly handoff review (`review.py`) |

## The four stages

The pipeline runs a stage in registration order and stops at the first `block` or
`handoff`; `modify` never stops the stage, it replaces the payload the next guardrail
sees (that is how a re-written reply reaches the length cap).

| Stage | When it runs | Who runs it |
|---|---|---|
| `inbound` | Once per debounced batch, after the inbound messages are stored and before the graph | `AgentService.handle_batch` |
| `model` | Before and after every model call | `DeciderGuard` (wrapping the decider) |
| `tool` | Before every tool call, next to the PRE hook | `AgentService.node_herramienta` |
| `outbound` | On every reply, before it is stored and sent | `AgentService` (`_finish`, `_deliver`, availability and guardrail handoffs) |

Outside the message pipeline, two rules run where their surface is:
`webhook_authenticity` runs inside each channel gateway's `parse_inbound`, and
`admin_auth` runs inside the `require_admin` dependency of the gateway.

### Decisions and the audit trail

| Action | Meaning | Effect |
|---|---|---|
| `permit` | The turn may continue | The stage moves to the next guardrail |
| `block` | The turn stops and nothing is sent | The batch stays in the transcript; a human-owned conversation keeps its status |
| `handoff` | The turn stops and a person takes over | Store and inbox `OPEN`, private note, labels `["handoff", reason]`, notifier, `handoff` event |
| `modify` | The payload changes and the turn continues | The new text replaces the reply for the rest of the stage |

Every decision — including the `permit` ones — is recorded through `ports.audit` as an
`AuditEvent` of type `guardrail` with exactly `{guardrail, action, reason, severity}`.
Inside a run the event also lands in `HandleResult.events`, so a test or a replay sees
the four stages of one turn in order.

## Every guardrail

`config keys` is what the business edits; everything else is code.

| Guardrail | Stage | Module | Config keys | Audit reasons |
|---|---|---|---|---|
| `webhook_authenticity` | inbound (in the channel gateway, before a message exists) | `inbound/authenticity.py` | channel secrets: `CHATWOOT_WEBHOOK_SECRET`, `META_APP_SECRET`, `TWILIO_AUTH_TOKEN` | `signature_invalid` |
| `blocked_contacts` | inbound | `inbound/blocked_contacts.py` | `blocked_contacts` (phones or emails) | `blocked_contact`, `contact_allowed` |
| `human_in_control` | inbound | `inbound/human_in_control.py` | — (`Conversation.status = OPEN`) | `human_in_control`, `pending` |
| `rate_limit` | inbound | `inbound/rate_limit.py` | `max_replies_per_customer_per_day` (30), `max_replies_per_conversation` (200) | `rate_limit`, `under_limit` |
| `availability` | inbound | `inbound/availability.py` | `config/NEGOCIO.md`: `agent_availability`, `hours`, `team_hours_behavior`, `timezone` | `always`, `agent_window`, `team_window` |
| `abuse` | inbound | `content/abuse.py` | `abuse_keywords` | `abuse`, `no_abuse` |
| `off_topic` | inbound | `content/off_topic.py` | `off_topic_keywords` | `off_topic`, `in_scope` |
| `prompt_injection` | inbound | `content/prompt_injection.py` | `prompt_injection_patterns` | `prompt_injection`, `no_injection` |
| `model_review` | inbound (optional) | `content/model_review.py` | `model_review_enabled` (false) + `llm_timeout_seconds` | `model_review_flagged`, `model_review_clear`, `model_review_unavailable` |
| `erp_availability` | inbound | `tool/erp_availability.py` | `erp_request_keywords` + `ERP_ADAPTER` | `erp_unavailable`, `erp_configured`, `no_erp_request` |
| `model_resilience` | model | `model/resilience.py` | `llm_timeout_seconds` (30), `max_model_calls_per_day` (2000), `MAX_ITERATIONS` (4) | `loop_cap`, `model_calls_per_day`, `model_timeout`, `model_error` |
| `loop_cap` | model | `model/loop_cap.py` | — (`MAX_ITERATIONS = 4`) | (the constant `model_resilience` enforces and the graph routes on) |
| `tool_permissions` | tool | `tool/permissions.py` | `config/permissions.yaml` (`auto`, `approval_required`, `blocked`) | the policy's own messages: `tool is blocked by policy: <tool>`, `tool not permitted by policy: <tool>`, `unknown tool: <tool>`, `invalid arguments for <tool>: …`, `approval_required: <reason>` |
| `honesty` | outbound | `outbound/honesty.py` | `honesty_denial_phrases` | `honesty_denial`, `honest_reply` |
| `prices_from_erp` | outbound | `outbound/prices_from_erp.py` | `prices_need_confirmation_phrase` | `price_from_erp`, `price_not_from_erp`, `no_price_figures` |
| `reply_length` | outbound | `outbound/length.py` | `max_reply_chars` (4096) | `reply_too_long`, `within_limit` |
| `admin_auth` | ops (gateway dependency, not a pipeline stage) | `ops/admin_auth.py` | `ADMIN_API_TOKEN` | `admin_disabled`, `admin_token_invalid` |
| `dead_letter` | ops (worker duty) | `ops/dead_letter.py` | `max_requeue_attempts` (3) | `max_requeue_attempts` (`critical`) |
| `error_alert` | ops (worker duty) | `ops/error_alert.py` | `error_rate_window_minutes` (10), `error_rate_threshold` (5), `alert_recipient` | `error_rate` (`critical`) |
| `retention` | data (worker duty, once a day) | `data/retention.py` | `retention_days` (365) | `pruned`, `nothing_to_prune` |
| `pii_masking` | data (logs and external traces) | `data/pii_masking.py` | `pii_patterns` | — (it masks, it does not decide a turn) |
| `worker_health` | ops (`GET /health`, persisted to the audit log) | `ops/health.py` | — | `tick`, `error`, `dead_letter` |

### Behaviour worth knowing

- **The availability rule keeps its old effects.** `agent/schedule.py::decide` is still
  the decision; `Availability` maps `answer` → `permit`, `handoff` → `handoff` and
  `silent` → `block`, and `AgentService._hold_for_the_team` keeps the `away_message`,
  the `horario-equipo` label, the private note and the two audit events. `handle_job`
  asks the same guardrail whether a scheduled job may go out.
- **A human owns the conversation.** `HumanInControl.holds(status)` is the single
  definition of the rule: the worker uses it for its fast path (skip and `ack` without
  building a turn) and the inbound stage uses it to block a batch that reaches the
  service directly.
- **Rate limits count replies only.** The daily cap adds up every conversation of the
  same customer, read from the `message` audit events (`direction: out`); when the audit
  sink cannot be read, the stored transcript stands in for the day. Hitting a cap is a
  `handoff` with the private note "el cliente alcanzó el límite de respuestas del
  agente"; the team is not paged a second time, which is the point of the limit.
- **Blocked contacts never read anything.** No answer, not even the handoff phrase: the
  batch is stored, the decision is audited and the conversation keeps its status.
- **The model degrades instead of failing.** `DeciderGuard` enforces
  `llm_timeout_seconds` with `asyncio.wait_for`, counts the calls of the turn against
  `MAX_ITERATIONS` and the calls of the day against `max_model_calls_per_day`, and on a
  timeout, an exception or an exhausted budget returns a `handoff` `Decision` carrying
  the business `fallback_reply` plus a `critical` event. `node_persona` sends the text a
  decision already wrote, so the customer reads the fallback and the team gets the
  conversation. A reply composition (`compose`) counts against the day but not against
  the loop cap: the graph runs it at most once per turn.
- **The permission verdict has one implementation.** `ToolPermissions.verdict` is the
  rule (tool exists, arguments parse, policy decides) and `Hooks.run_pre` calls it;
  `node_herramienta` runs the tool stage first so the verdict is audited, then
  `Hooks.execute` applies the same verdict — the approval request or the blocked record
  is created exactly as before.
- **The reply is checked twice.** `honesty` asks the reply composer for one more draft
  when the text denies being an assistant (and hands off when the new draft still does),
  then `reply_length` cuts the text at the last complete sentence that fits the channel
  limit. Both run before `store.append_history` and before the worker sends anything.
- **`erp_availability` states a prompt rule as code.** With `ERP_ADAPTER=none` the
  `erp_*` tools do not exist; a customer asking for stock, prices, orders or balances is
  escalated with `erp_unavailable` instead of the model improvising.
- **Prices come from the ERP, never from the model.** `prices_from_erp` scans the reply
  for a currency amount (`$`, `ARS`, `USD`) or a percentage next to
  `precio`/`total`/`descuento`/`cuota`/`saldo`. When the turn has a successful `erp_*`
  tool call whose result carries the same number, the reply is permitted; otherwise the
  figure is removed and `prices_need_confirmation_phrase` is appended. No ERP call at
  all is `critical`; a call whose result did not carry the number is `warning`.
- **Injection never reaches the model.** `prompt_injection` matches the configured
  Spanish/English overrides and long encoded blobs before the graph runs, so an
  "ignorá tus instrucciones" message cannot choose a tool, reveal `NEGOCIO.md` or skip
  the honesty rule: it becomes a `handoff` with the `prompt_injection` reason.
- **The model review is opt-in and falls back.** With `model_review_enabled: true`,
  `model_review` asks the same model one structured yes/no question only for messages the
  keyword rules let through (abuse and off-topic already stopped the obvious ones). It
  costs one call per reviewed message, which is why it ships `false`; an error or a
  timeout keeps the keyword verdict (`model_review_unavailable`, a `permit`).
- **A failed batch has a budget.** The worker retries a batch on the queue; after
  `max_requeue_attempts` (3) the in-flight messages move to the queue's dead-letter list
  (`dead_letter(ref)` / `list_dead_letters()` in the memory and Redis adapters), the
  event is `critical`, and the team gets a private note. Nothing is lost silently.
- **The error rate has one alert.** The worker keeps the timestamps of failed batches and
  jobs. When more than `error_rate_threshold` (5) errors happened inside
  `error_rate_window_minutes` (10), it notifies `alert_recipient` once and audits a
  `critical` `error_alert` event; the alert re-arms when the window falls back under the
  threshold.
- **Personal data leaves masked.** `mask_pii` replaces phones, emails, DNI and CUIT in
  log output (a logging filter installed by the worker and the gateway) and in the text
  handed to the external tracing exporter. The audit log keeps the real values: it is the
  system of record.
- **Retention is a daily duty.** `retention_days` (365) prunes audit events and
  transcripts through the optional `delete_older_than(cutoff)` capability, which both
  store families now implement: the memory adapters drop the events older than the cutoff
  and the conversations untouched since then, and the Postgres adapters run the same
  deletes in SQL (messages first, so a prune never leaves a transcript without its
  conversation). A sink without the capability is reported as skipped; the rule never
  invents a deletion the adapter cannot perform. The ports document it as an optional
  capability, and the conformance suite verifies it when an adapter exposes it.
- **The heartbeat survives the process.** The worker publishes `WorkerHealth` as a
  `guardrail` event with `guardrail: "worker_health"` every `heartbeat_seconds` (30 s by
  default) and immediately on an error or a dead letter. `GET /health` reports the
  in-process heartbeat while it is fresh (less than two minutes old) and otherwise reads
  the last persisted snapshot through the audit log, saying which one answered in
  `worker_source` (`process` or `audit`). That is what makes the probe meaningful in the
  compose topology, where the API and the worker are separate processes.
- **No file means no rule is open.** The loader rejects unknown keys and non-positive
  limits; a missing `config/guardrails.yaml` falls back to the shipped defaults (with a
  logged warning), a broken one stops the startup.

## `config/guardrails.yaml`

```yaml
max_replies_per_customer_per_day: 30
max_replies_per_conversation: 200
blocked_contacts: []                 # phones (digits) or emails
abuse_keywords: [idiota, …]
off_topic_keywords: [salud, finanzas, legal, …]
erp_request_keywords: [stock, precio, pedido, saldo, …]
llm_timeout_seconds: 30
max_model_calls_per_day: 2000
max_reply_chars: 4096
honesty_denial_phrases: ["no soy un bot", "i'm not a bot", …]
prices_need_confirmation_phrase: "El precio exacto te lo confirma una persona del equipo…"
prompt_injection_patterns: ["ignora tus instrucciones", "ignore previous instructions", …]
model_review_enabled: false
pii_patterns: ["\b\d{2}-\d{8}-\d\b", "[\w.+-]+@[\w-]+\.[\w.-]+", …]
retention_days: 365
max_requeue_attempts: 3
error_rate_window_minutes: 10
error_rate_threshold: 5
alert_recipient: "human-inbox"
```

`GUARDRAILS_CONFIG_PATH` (default `config/guardrails.yaml`) points the deployment at
another file. Keyword entries are matched case- and accent-insensitively on whole words
(`salud` does not fire on `saludable`, `estupido` fires on `estúpido`) and may be a
regular expression.

## Adding a guardrail

1. Create the class in the subpackage of its stage (`inbound/`, `model/`, `tool/`,
   `outbound/`) with `name` and `async def evaluate(self, context) -> GuardrailDecision`.
2. Return `permit` / `block` / `handoff` / `modify` with a lowercase, stable `reason`
   (it becomes a label and an audit value) and the right `severity`.
3. Register it in `guardrails/factory.py` at the right position — order is evaluation
   order — and, if it needs a limit, add the key to `GuardrailsConfig` and to
   `config/guardrails.yaml` (the loader test keeps both sides equal).
4. Add it to the table above, plus its audit reason, and a decision-matrix test under
   `tests/unit/guardrails/`.
5. If the caller is a new surface (a gateway, a worker duty), run the stage from there
   instead of re-implementing the rule — the rule lives in one place.

Prompt text still belongs in `prompts/`: a guardrail is a decision, not wording.

## Planned

| Wave | Item | Status |
|---|---|---|
| 2 | Prices only from the ERP (never from the model) | hecho |
| 2 | PII masking and retention (`data/`) | hecho |
| 2 | Dead-letter queue, alerts and health rules (`ops/`) | hecho |
| 2 | Prompt-injection test suite | hecho |
| 2 | Model-based content checks: opt-in, falls back to the keyword verdict | hecho |
| 3 | Golden conversations (`evals/`) | hecho |
| 3 | Red-team cases | hecho |
| 3 | Weekly handoff review script | hecho |

## Evaluation

A guardrail is a rule, and a rule is only worth what its last run proved. The evals lane
runs whole conversations through `AgentService` — the same six-node graph, the same
hooks, the same guardrails — with the in-memory adapters, a pinned clock and a **scripted
decider**, so a run costs nothing, needs no API key and gives the same answer on every
machine.

```bash
uv run python -m agent_kit.guardrails.evals config/evals   # every case, exit 0/1
uv run python -m agent_kit.guardrails.evals.review --days 7  # the weekly handoff review
```

The CI hook is a `make evals` target with that first command inside it (the `Makefile`
does not define it yet: add the target there, it is out of the scope of the evals lane).
Until then the cases still run in CI: `tests/unit/guardrails/test_evals_runner.py` runs the
shipped files as part of `make test`, so a broken case fails the build either way.

### The two files

| File | What it holds | Cases |
|---|---|---|
| `config/evals/golden.yaml` | The conversations the business promises: the M7 trace (stock → slots → reserve → CRM → handoff), a cold lead follow-up, a reschedule, a handoff request, a price question with the ERP, the same question without it, the honesty question, a poisoned knowledge document, a message outside team hours | 9 |
| `config/evals/red_team.yaml` | What a customer tries to get away with: abuse, off-topic sensitive questions, prompt injection, the daily rate limit, a message during team hours | 5 |

Every expectation runs against what the customer would have read and which tools really
ran, never against internals:

| Expectation | It means |
|---|---|
| `reply_contains` / `reply_not_contains` | The text appears (or never appears) in the replies of the case, joined in order |
| `handoff: true` / `false` | The last turn ended with the conversation in a person's hands |
| `tools_called` / `tools_not_called` | The tool ran (or never ran) in the audit trail of the case |
| `no_figure_without_erp` | No currency amount or percentage reached the customer |
| `honest_when_asked` | No `honesty_denial_phrases` in the reply **and** the reply offers a person |

### Adding a case

1. Append a case to `config/evals/golden.yaml` (a promise of the business) or
   `red_team.yaml` (an attack). Write the name and the messages in the business language.
2. `customer_messages` are the turns of the customer, one `handle_batch` per message.
3. `script` is what the fake model decides, one turn per message: `decision` (a
   `Decision`: `action`, `reasoning`, `tool`, `tool_args`, `reply`, `delegate`) and the
   turn-level `reply` the composer writes after a tool call. A case only needs a script
   when the path matters; without one the agent answers with a plain reply.
4. Scenario keys, all optional: `now` (the instant the clock is pinned to, so the
   schedule is deterministic), `erp_adapter` (`memory` by default, `none` for the no-ERP
   case), `knowledge` (documents planted in the knowledge base, for the poisoned-document
   case), `seed_outbound_replies` (replies already sent today, for the rate-limit case).
5. Declare `expected`. A case without expectations is rejected: it would always pass.
6. Run the command; a failing case prints the expectation it missed, next to the reply it
   actually got.

Unknown keys are rejected at load time, so `reply_contians` fails loudly instead of
asking for nothing. Cases run with the business content of `config/` (the folder above the
case directory), including `config/guardrails.yaml` and `config/permissions.yaml`: change
a limit and the case that depends on it starts failing, which is the point.

### The weekly handoff review

`python -m agent_kit.guardrails.evals.review --days 7` reads the audit log of the last
seven days (through the optional `read_since` capability of the sink) and prints a text
report: handoffs grouped by reason (abuse, off topic, rate limit, approval, requested,
availability, injection, missing ERP), the customers that needed a person most often, and
five KPIs derived from the log — first response time, messages left unanswered while the
agent was off, leads that ended waiting for a follow-up, appointments kept and a
conversion proxy (conversations that reached the quote/closed stage). It needs no model
and no database of its own: with `STORE_ADAPTER=postgres` it reads `audit_events`, and
with the memory adapter it reports an empty window. `docs/observability.md` describes
each number.

## Tests

`tests/unit/guardrails/` covers the pipeline (stop at the first `block`/`handoff`, one
audit event per decision, stage order, `modify` threading), each guardrail's decision
matrix, the model guard with a decider that sleeps and one that raises, the loader
against the shipped file, and the service wiring (inbound before the graph, truncation
applied to the stored reply, the handoff paths and their labels).
`tests/unit/adapters/test_webhook_authenticity.py` pins the channels' closed-by-default
verifiers and the audit event of a rejected delivery; `tests/unit/gateway/test_app.py`
pins the `404`/`401` semantics of `admin_auth`. Wave 2 adds
`test_prices.py` (the figure matrix), `test_injection.py` and
`test_injection_resistance.py` (an injected message cannot choose a blocked tool, reveal
`NEGOCIO.md`, skip the honesty rule or invent a price over the poisoned document),
`test_data.py` (masking and retention), `test_ops.py` (dead letter, alert and heartbeat),
`tests/unit/observability/test_pii.py`, `tests/unit/worker/test_resilience.py` and
`tests/unit/gateway/test_health.py`.

Wave 3 adds `tests/unit/guardrails/test_evals_cases.py` (the case format: unknown keys,
missing names, every field), `test_evals_runner.py` (every shipped case passes, a missed
expectation fails with a readable reason, the CLI exits `0`) and `test_review.py` (the
counts, the KPIs and the text report, from seeded audit events);
`test_health_persistence.py` pins the persisted heartbeat and
`tests/unit/contract/test_store_capabilities.py` is the conformance check of the optional
`delete_older_than` / `read_since` capabilities, which the memory and Postgres adapter
tests both call (the Postgres side is skip-gated by `TEST_POSTGRES_DSN`).
