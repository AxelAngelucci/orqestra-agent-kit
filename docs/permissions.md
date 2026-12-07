# Permissions

Every tool call passes a gate before it runs. The gate is one file
(`config/permissions.yaml`), one policy object
(`src/agent_kit/agent/permissions.py`) and one hook (`src/agent_kit/agent/hooks.py`). The
model cannot bypass it: it only chooses a tool name, and the name is what the policy
matches.

## `config/permissions.yaml`

```yaml
auto:                       # the agent may call these alone
  - crm_*                   # exact names or fnmatch patterns
  - kb_search
approval_required:          # a human must approve when a parameter crosses a threshold
  erp_create_quote:
    total: 5000
  erp_create_order:
    total: 5000
blocked:                    # never, whatever else matches
  - erp_delete_*
  - "*__delete_*"           # MCP tool names are `<server>__<tool>`
```

- Three keys only: `auto`, `approval_required`, `blocked`. Any other key is a
  `ValueError` at load time (`PermissionPolicy.from_mapping`), so a typo cannot silently
  disable a rule.
- Pattern matching is `fnmatch.fnmatchcase`, so `crm_*` covers every CRM tool.
- **MCP names need the `__`**: a tool registered as `<server>__<tool>` is only matched by
  a pattern that contains the `__` separator. `crm_*` covers `crm_add_note` but **not**
  `crm__delete_all`, and `"*.delete_*"` never matches an MCP name — that is why the
  shipped file uses `"*__delete_*"`. Trust a whole server explicitly with `docs__*`.
- **Deny by default**: a tool that matches no section is blocked
  (`tool not permitted by policy: <name>`). A tool that is not in the registry at all is
  blocked earlier, with `unknown tool: <name>`.
- Evaluation order is `blocked` → `approval_required` → `auto`. `blocked` wins over
  everything, which is why `"*__delete_*"` cannot be re-allowed by a broader `auto`
  pattern.

### Threshold semantics

`approval_required` maps a tool to `{parameter: max_value}`. For each parameter:

| Argument | Verdict |
|---|---|
| value `>` threshold | `NeedsApproval("… total=6000 exceeds 5000")` |
| value `==` threshold | `Allowed` (the boundary is still automatic) |
| parameter missing (`None`) | `NeedsApproval("… total is required to check the 5000 threshold")` |
| value not comparable as a number | `NeedsApproval("… total='mucho' is not comparable with the 5000 threshold")` |

The last two rows are deliberate: an unverifiable amount is treated as "ask a human",
never as "small enough". Values are compared as `Decimal`, so `"5000.00"` and `5000` are
the same threshold check. The shipped file gates `erp_create_quote` and
`erp_create_order` on `total: 5000`, which matches the `total` field of the tool's
argument schema (`agent/tools.py::DraftArgs`).

The shipped policy covers every native tool; `tests/unit/agent/test_permissions.py`
fails if a new native tool is left out of `config/permissions.yaml`.

## How the hooks gate a tool

```
decidir --> herramienta --> Hooks.execute(tool, args)
                            ├─ run_pre:  tool exists?          no  -> Blocked
                            │            args valid?           no  -> Blocked
                            │            permission policy  -> Allowed | NeedsApproval | Blocked
                            ├─ allowed  -> ToolRegistry.run
                            └─ run_post: ToolCallRecord + tool_call audit event
                                         (+ error audit event when the status is ERROR)
```

- `Hooks.run_pre` validates the arguments against the tool's pydantic schema before any
  permission check, so a malformed call is blocked with
  `invalid arguments for <tool>: <field>: <message>` and never reaches the integration.
- `Hooks.execute` refuses to run a tool that was not `Allowed`; a refusal still produces a
  `ToolCallRecord` and a `tool_call` audit event with status `needs_approval` or
  `blocked`, so the trail shows what the agent tried.
- `Hooks.execute_approved` is the only path that runs a tool without asking for an
  approval again, and it is reached only from `AgentService.resume_approval` after a human
  approved the call. It is not a bypass: the tool must still exist, its arguments must
  still satisfy the schema, the current policy must not block it, and the approval must
  cover exactly that tool and those arguments (`ValueError` otherwise). Only the
  threshold gate is skipped. The POST hook still runs, so an approved call is audited like
  any other.
- `agent/mcp_tools.py` registers external MCP tools as `<server>__<tool>`; the policy
  matches that name under the `__` rule above, so `docs__*` or `"*__delete_*"` work for
  MCP tools exactly as `crm_*` works for native ones.

`ToolStatus` values (`domain/tools.py`) are `ok`, `error`, `needs_approval`, `blocked`.

## The approval flow

1. **Request.** `node_herramienta` gets `NeedsApproval` and stores
   `Approval(id=uuid4().hex, conversation=…, tool=…, args=…)` in the `ApprovalStore`,
   records an `approval` audit event, and returns `Command(goto="persona")` with a handoff
   summary whose `requested` field carries the policy reason.
2. **Handoff.** `node_persona` sets the conversation (and the Chatwoot conversation) to
   `open`, writes the private note, adds the labels `["handoff", "approval", …]`, notifies
   the human and records the `handoff` event. The customer receives one of the business
   `handoff_phrases` (or `handoff_message` when the list is empty).
3. **Decision.** A human calls the admin API:

```bash
curl -X POST https://agent.example.com/admin/approvals/<id>/decide \
  -H "Authorization: Bearer $ADMIN_API_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"decision": "approved", "by": "supervisor"}'
```

   `GET /admin/approvals/<id>` returns `{id, conversation, tool, args, status, decided_by}`.
   `decision` is `approved` or `rejected`; anything else is a `422`. Route behaviour:
   `404 unknown approval`, `404 admin API is disabled` when `ADMIN_API_TOKEN` is unset,
   `401 invalid admin token` for a wrong or missing bearer token.
4. **Approved.** `ApprovalStore.decide` records the decision, then the gateway calls
   `AgentService.resume_approval(id)`: it loads the approval and the contact, re-runs the
   tool through `Hooks.execute_approved`, composes the reply (or falls back to the business
   `fallback_reply`) and delivers it, which sets the conversation back to `pending`.
5. **Approved but failed.** If the approved call itself fails (the integration errors, or
   the policy blocks the tool meanwhile), the conversation goes through the full handoff
   again with reason `approval_failed` and stays `open` for a human.
6. **Rejected.** The tool never runs, and the conversation goes through the same handoff
   effects as a requested handoff: store and inbox `open`, private note with the reason,
   handoff labels, human notification, CRM note, plus an `error` event with
   `code: "approval_rejected"` next to the `approval` event.
7. **Resume preconditions.** `resume_approval` raises `LookupError` for an unknown id and
   `ValueError` while the approval is still `pending`.

Error codes you will see in the audit trail around approvals: `approval_rejected` and
`approval_failed` (plus `tool_blocked` when the tool was refused before any approval was
requested).

Approvals survive restarts when `STORE_ADAPTER=postgres` (`PostgresApprovalStore`); with
`memory` they live for the lifetime of the process, which is enough for a local demo but
not for a deployment where a human may take minutes to answer.

## Availability schedule

Before a batch reaches the graph, the inbound stage of the guardrails pipeline
(`guardrails/inbound/availability.py`, backed by `agent/schedule.py::decide`) checks
whether the agent may answer right now. The authority is the
business file, not a code constant:

| `config/NEGOCIO.md` key | Values | Meaning |
|---|---|---|
| `agent_availability` | `always` (default), `outside_business_hours`, `business_hours` | Which side of the `hours` window the agent covers |
| `hours` | `{day or day range: time range or cerrado}` | The team's opening hours, e.g. `lunes a viernes: "09:00 a 18:00"`, `sábados: "09:00-13:00"`, `domingos: "cerrado"` |
| `team_hours_behavior` | `handoff` (default), `silent` | What a message that arrives while the agent is off does |
| `away_message` | text | The reply the customer gets on a `handoff` |
| `timezone` | IANA name (default: `BUSINESS_TIMEZONE`, itself defaulting to `UTC`) | The zone `hours` is written in |

`hours` is parsed by `domain/business.py::parse_business_hours`, which accepts Spanish day
names and abbreviations (`lunes a viernes`, `lun-vie`, `mié`, `sábados`), the time ranges
`09:00 a 18:00` and `09:00-18:00`, and `cerrado`; anything else raises a `ValueError` that
names the offending entry. A profile that schedules the agent is rejected at load time when
its `hours` is missing, empty or unparsable, so a typo cannot silently turn the agent off.

`decide(business, now, clock=...)` returns `ScheduleDecision(action, reason)`:

| Situation | `action` | Effect in `handle_batch` |
|---|---|---|
| `always`, or the agent window is open | `answer` | The six-node graph runs as usual |
| Team on duty, `team_hours_behavior: handoff` | `handoff` | The graph is skipped, `away_message` (when set) is sent through the store as the reply, and the shared `_hand_off` runs: store and inbox `OPEN`, private note `llegó en horario de atención` plus the hours, labels `handoff` + `horario-equipo`, human notification, `handoff` event. The CRM stage is left alone: nobody qualified the lead |
| Team on duty, `team_hours_behavior: silent` | `silent` | No reply and no handoff. The inbound stays in the transcript, the conversation stays `PENDING`, and the audit trail gets a `decision` event (`{"skipped": true, "what": "team_hours", ...}`) plus a `message` event (`{"skipped": "team_hours", "count": N, ...}`) so the team sees the batch in the inbox timeline |

Scheduled work follows the same decision: `handle_job` reschedules the job to the next
opening of the agent window (`ports.scheduler.schedule`) and records
`{"skipped": true, "what": "follow_up"|"reminder", "rescheduled_for": ...}` instead of
sending a follow-up or a reminder while the agent is off. The clock is injectable
(`AgentService(clock=...)`), which is what the tests use to pin an instant.

## What is not a permission

The permission file governs **tool calls**. It does not govern reading the knowledge
base, writing the transcript, or sending the reply — those are part of the agent loop.
Anything that touches a business system (CRM, ERP, calendar, inbox) is a tool and
therefore is governed.
