# Integrations

Every business system sits behind a port, so the agent calls `ports.crm`,
`ports.erp`, `ports.calendar` and `ports.knowledge` and never a vendor SDK.

## The four business ports

| Port | Methods |
|---|---|
| `CRM` (`src/agent_kit/ports/crm.py`) | `find_contact(phone_or_email)`, `upsert_contact(contact)`, `set_stage(contact_id, stage)`, `add_note(contact_id, text)`, `set_next_step(contact_id, step, due=None)` |
| `ERP` (`src/agent_kit/ports/erp.py`) | `stock(product)`, `price(product)`, `order_status(order_id)`, `balance(customer_id)`, `create_quote(draft)`, `create_order(draft)` |
| `Calendar` (`src/agent_kit/ports/calendar.py`) | `free_slots(service, start, end)`, `reserve(slot, contact)`, `reschedule(booking_id, new_slot)`, `cancel(booking_id)` |
| `KnowledgeBase` (`src/agent_kit/ports/knowledge.py`) | `search(query, k=4)` |

Adapters raise `LookupError` for unknown ids (and, in the calendar, for windows outside
business hours or already taken). `ToolRegistry.run` turns that into a `ToolError`, which
the POST hook records as a failed `tool_call` event instead of crashing the graph.

What ships, and what it is for:

| Port | Adapter | Selection | Credentials |
|---|---|---|---|
| CRM | `memory` (dictionary), `chatwoot` (contacts as CRM), `hubspot` | `CRM_ADAPTER=memory\|chatwoot\|hubspot` | none / Chatwoot / `HUBSPOT_API_TOKEN` |
| ERP | `memory` (demo catalogue), `none` (no ERP), `excel` (workbook or CSV), `sheets` (Google spreadsheet), `rest` (config-driven) | `ERP_ADAPTER=memory\|none\|excel\|sheets\|rest` | none / `ERP_FILE_PATH` / `ERP_SHEETS_SPREADSHEET_ID`, `ERP_SHEETS_CREDENTIALS_FILE` / `ERP_BASE_URL`, `ERP_API_KEY`, `ERP_CONFIG_PATH` |
| Calendar | `memory` (30-minute grid), `google` | `CALENDAR_ADAPTER=memory\|google` | none / `GOOGLE_SERVICE_ACCOUNT_JSON_PATH`, `GOOGLE_CALENDAR_ID` |
| KnowledgeBase | `inmemory` (markdown, text, PDF, Word, Excel, CSV, JSON) | `KB_ADAPTER=memory` | none (embeddings only when `LLM_API_KEY` is set) |

`STORE_ADAPTER=memory|postgres` also selects the `AuditLog`, `ApprovalStore` and
`Scheduler` implementations: with `postgres` all four share one `PostgresDatabase`
(`adapters/store/postgres.py`) and `prepare_ports` creates the tables.

## CRM

### HubSpot (`CRM_ADAPTER=hubspot`)

`HUBSPOT_API_TOKEN` is a private-app token with CRM scopes. Mapping
(`adapters/crm/hubspot/crm.py`):

- `Contact.name` → `firstname` / `lastname`; `phone` and `email` are the lookup
  properties (`@` decides which one `find_contact` searches).
- `stage`, `next_step` and `next_step_due` are **contact properties**: create them in
  HubSpot (or repoint the constants in `adapters/crm/hubspot/client.py`).
- `add_note` creates a note engagement associated with the contact.
- `upsert_contact` with an `id` only updates identity fields; `stage` and the next step
  are owned by `set_stage` / `set_next_step`, so a re-sync does not reset the
  qualification.

### Chatwoot contacts as CRM (`CRM_ADAPTER=chatwoot`)

The same Chatwoot deployment can be the CRM: `adapters/crm/chatwoot/crm.py` stores
`stage`, `next_step` and `next_step_due` as **contact custom attributes** (create them as
text/date attributes in Chatwoot), notes go to the contact timeline, and the adapter
shares the REST client with the inbox adapter when both are enabled. It depends on the
contacts slice of the API through the `ChatwootContactsAPI` protocol, so it never imports
the inbox package.

## ERP (optional: `none`, `excel`, `sheets` or `rest`)

The ERP is the one port a business often does not have. `ERP_ADAPTER` therefore has four
useful answers, and the default demo catalogue (`memory`) for a deployment that just wants
to see the agent work:

| Value | Reads from | Needs |
|---|---|---|
| `none` | nowhere | nothing |
| `excel` | an `.xlsx` workbook with three tabs, or a `.csv`/`.tsv` products table | `ERP_FILE_PATH` |
| `sheets` | the same three tabs in a Google spreadsheet | `ERP_SHEETS_SPREADSHEET_ID`, `ERP_SHEETS_CREDENTIALS_FILE` (defaults to `GOOGLE_SERVICE_ACCOUNT_JSON_PATH`) |
| `rest` | any HTTP API | `ERP_BASE_URL`, `ERP_API_KEY`, `ERP_CONFIG_PATH` |

### No ERP at all (`ERP_ADAPTER=none`)

`adapters/erp/none.py` refuses every port method with `LookupError("ERP no configurado: …")`,
so a tool call can never come back with invented stock, prices, orders or balances. Two
further pieces keep the model honest:

- `build_tool_registry(ports, settings=…)` registers no `erp_*` tool, so the decision
  prompt does not offer them at all (`ERP_TOOL_NAMES` lists the six);
- `prompts/decidir.md` tells the model that when the tool list carries no ERP tool the
  business has no ERP, and that it must hand the conversation to a person with a
  one-line summary of the missing fact; `prompts/consultar-erp.md` repeats the rule for
  the ERP consultant answers.

No credential is required, and the rest of the agent (channels, CRM, calendar,
knowledge base) works unchanged.

With any ERP adapter the outbound `prices_from_erp` guardrail completes the rule: a reply
that carries a price, total or discount the ERP did not return has the figure removed and
the business confirmation phrase added. The knowledge base is for policies and
procedures; a poisoned document cannot change a price answer, because the figure has to
come from the tool result.

### Spreadsheet ERP (`ERP_ADAPTER=excel` / `sheets`)

Both adapters read the same layout and turn it into the catalogue `MemoryERP` already
serves (`adapters/erp/layout.py`), so quotes and orders created by the agent keep working:

| Tab | Columns |
|---|---|
| `productos` | `sku` (required), `nombre`, `stock`, `precio` (required), `moneda` |
| `pedidos` | `id` (required), `cliente`, `estado`, `total` |
| `saldos` | `cliente` (required), `saldo` (required), `moneda` |

Tab and column names are matched case-insensitively, the first row is the header, and every
amount is parsed from the text the file spells (`21500.00` stays `21500.00`). A missing tab
raises `LookupError` naming it; a missing required column or a blank required cell raises
`ValueError` naming it — the adapters never guess a price or a balance. An empty `stock`
cell counts as zero.

```bash
ERP_ADAPTER=excel ERP_FILE_PATH=config/erp/productos.example.csv
ERP_ADAPTER=excel ERP_FILE_PATH=/srv/erp/stock.xlsx     # the three tabs
```

A `.csv`/`.tsv` file is a single `productos` table (separator sniffed, UTF-8 or Latin-1):
the stopgap for a business whose stock lives in a spreadsheet export. `read_table` in
`adapters/kb/loaders.py` is the shared reader (it returns the rows as text, the same
renderer the knowledge base uses).

`ERP_ADAPTER=sheets` reads the tabs with the Sheets API v4 `values.get`, authenticated with
the service-account JWT flow (`adapters/erp/service_account.py`, the same four steps as the
calendar adapter; no Google client libraries). Share the spreadsheet with the service
account's `client_email` (read-only is enough) and copy the id from the URL (between `/d/`
and `/edit`). The tabs are cached for `ERP_RELOAD_SECONDS` (default 300).

Reloading is what makes a spreadsheet usable in production: `ExcelERP` re-reads the file
when its modification time changed and at most once per `ERP_RELOAD_SECONDS`; `SheetsERP`
fetches the tabs again when that window elapsed. `ERP_RELOAD_SECONDS=0` checks on every
call. Quotes and orders already created survive a reload. `config/erp/README.md` documents
the layout in Spanish, for the person who owns the sheet.

### Generic REST/OpenAPI (`ERP_ADAPTER=rest`)

Nothing about a concrete ERP is compiled in: `adapters/erp/rest.py` reads a YAML mapping.

```bash
cp config/erp/rest.example.yaml config/erp/rest.yaml   # then edit it
export ERP_ADAPTER=rest ERP_BASE_URL=https://erp.example.com/api/v1 ERP_CONFIG_PATH=config/erp/rest.yaml
export ERP_API_KEY=...                                  # optional, sent through `auth`
```

Mapping keys (all of `config/erp/rest.example.yaml` is a working example):

| Key | Meaning |
|---|---|
| `base_url` | Root of the API (overridden by `ERP_BASE_URL`) |
| `currency` | Default currency when the answer does not carry one |
| `auth.header`, `auth.prefix` | Header the API key travels in, as `{prefix}{api_key}` (e.g. `X-API-Key`, `Bearer `) |
| `headers` | Extra headers sent with every request |
| `endpoints.<op>.path` | Path with `{placeholders}` filled from the call arguments |
| `endpoints.<op>.method` | `GET`, `POST`, `PUT` or `PATCH` (default `GET`) |
| `endpoints.<op>.params` | Query parameters; `"{field}"` takes a call argument, anything else is literal |
| `endpoints.<op>.body` | JSON body; a value that is exactly `"{field}"` keeps the argument's JSON type |
| `endpoints.<op>.response_json_path` | Dotted path to the answer value (lists use indexes) |
| `endpoints.<op>.currency_json_path` | Optional dotted path to the answer currency |
| `endpoints.<op>.response_map` | Extra fields by dotted path (`status`, `updated_at`) |

The six required operations are `stock`, `price`, `order_status`, `balance`,
`create_quote` and `create_order`; a mapping that omits one fails validation at startup.
Available placeholders: `product`, `order_id`, `customer_id`, `quantity`, `notes`.
`404`/`410` answers become `LookupError`; a response without the configured field raises
`ValueError`, so a wrong mapping fails loudly instead of inventing data.

`config/erp/memory.yaml` is the demo catalogue the in-memory adapter reads (products,
orders, balances); it falls back to an identical copy embedded in the module when the
file is absent in the container.

## Calendar — Google (`CALENDAR_ADAPTER=google`)

1. Create a service account in Google Cloud, enable the Calendar API, download the JSON
   key and point `GOOGLE_SERVICE_ACCOUNT_JSON_PATH` at it.
2. Share the target calendar with the service account's `client_email` (write
   permission) and set `GOOGLE_CALENDAR_ID` (an address, or `primary`).
3. `adapters/calendar/google.py` signs an RS256 JWT assertion with the `calendar` scope,
   exchanges it at the token endpoint (cached until shortly before it expires), and uses
   the token for `freeBusy.query` and the `events` collection. No OAuth consent flow and
   no Google client libraries are involved.

Slot geometry is shared with the in-memory adapter (`adapters/calendar/slots.py`):
30-minute slots (`SLOT_MINUTES = 30`) inside business hours
(`DEFAULT_BUSINESS_HOURS`: Monday–Friday 09:00–18:00, Saturday 09:00–13:00, Sunday
closed). A deployment with a different schedule passes its own `business_hours` mapping
to the adapter; `MemoryCalendar` and `GoogleCalendar` both accept it.

## Knowledge base

`InMemoryKnowledgeBase` (`adapters/kb/inmemory.py`) reads every supported file under
`config/knowledge/`, recursively, through `adapters/kb/loaders.py`:

| Extension | One document per | Notes |
|---|---|---|
| `.md` | heading | the original markdown behaviour |
| `.txt` | paragraph (blank line) | hard-wrapped above 1 200 characters |
| `.pdf` | page | title from the first line or the file name; a page without text (scanned) warns and is skipped |
| `.docx` | Heading 1/2/3 section | tables become Markdown tables |
| `.xlsx`, `.xlsm` | sheet | read-only and `data_only`, first row is the header |
| `.csv`, `.tsv` | file | delimiter sniffed, UTF-8 with a Latin-1 fallback |
| `.json` | object | a list yields one document per object, a dict yields one |
| `.jsonl` | line | one document per JSON line |

**Row-to-text rule** (`.xlsx`, `.xlsm`, `.csv`, `.tsv`): the first row is the header and every
following row becomes one line `column: value; column: value`. Numbers keep the exact text of
the file — `1999.99` stays `1999.99`, it is never rounded — empty cells are dropped, and nested
JSON keys are flattened with dots (`detalle.cuotas.0: 12`).

**Size limits:** chunks never exceed 1 200 characters, and at most 500 rows are read per sheet
or delimited file; the rest is dropped with a warning so one big export cannot flood the index.

`search(query, k)` is unchanged: with `LLM_API_KEY` set, chunks are embedded with
`text-embedding-3-small` and matched by cosine similarity; without it, a deterministic TF-IDF
cosine over accent-folded tokens is used, so demos and tests work offline.

A corrupt or unsupported file never breaks the corpus: the loader raises `LoaderError`, the
adapter logs one line, records the file in `load_report()` with the reason and keeps going. A
`README.md` inside the folder is not indexed (it documents the folder, it is not business
knowledge).

```bash
uv run python -m agent_kit.adapters.kb config/knowledge
```

prints the load report — every file that was read with its document and chunk counts, every
file that was skipped with the reason — so the owner (or the guided setup skill) can confirm
what the agent will find. The worker logs the same skip lines at startup (one `logging.info`
per skipped file).

The shipped example covers financing, warranty/registration and service/parts (Spanish, because
it is business content).

**Recommendation:** documents belong in the knowledge base (what a policy says, how a procedure
works, what is included in a service); live numbers belong to the ERP. Prices, stock and order
status change every day and the agent must read them from `ports.erp`, not from a copy. When the
business has no ERP yet, point `ERP_ADAPTER=excel` at its price list (`config/erp/README.md`):
that keeps the exact price text and every tool working, and switching to `sheets` or `rest` later
needs no change to the documents.

## External MCP servers

`MCP_SERVERS` is a JSON list. Each entry names a server; its tools join the same registry
as the native tools, registered as `<server>__<tool>` and matched by that name in
`config/permissions.yaml`.

```json
[
  {"name": "files", "transport": "stdio",
   "command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem", "/srv/docs"]},
  {"name": "docs", "transport": "http", "url": "https://mcp.example.com/mcp",
   "headers": {"Authorization": "Bearer ${DOCS_TOKEN}"}}
]
```

- Transports: `stdio` (needs `command`, optional `args`/`env`) and HTTP (`http`,
  `streamable_http`, `streamable-http`, `sse`; needs `url`, optional `headers`). When
  `transport` is omitted it is inferred: `stdio` if `command` is present, else `http`.
- `${VAR}` in `headers`/`env` is expanded from the process environment; an unset variable
  is a startup error, so a credential is never sent as the literal `${VAR}`.
- Loading happens in the composition root (`build_runtime`) through
  `agent/mcp_tools.py` (`build_connections`, `create_mcp_client`, `load_mcp_tools`) and
  `AgentService.register_mcp_tools(server, tools)`. The client is a
  `MultiServerMCPClient` created with `tool_name_prefix=False`, because the registry adds
  the `<server>__` prefix itself.
- Governance: MCP tools go through the same PRE/POST hooks and permissions. Deny by
  default, so allow them explicitly, e.g. `auto: [docs__*]` for a trusted server, or an
  `approval_required` threshold for a tool that spends money. A pattern without the `__`
  separator never matches an MCP name, so `crm_*` does not whitelist `crm__delete_all`.
- Default is `MCP_SERVERS=[]`: no client is created and no network call is made.

## Prompt templates

Everything the agent says to a model lives in `prompts/`, one markdown file per role.
Editing one is a content change, not a code change:

| Template | Role it drives |
|---|---|
| `sistema.md` | Identity, tone, business rules, what it may promise or escalate, and the honesty rule ("si te preguntan si sos un bot, respondé con honestidad y ofrecé pasar a una persona") |
| `decidir.md` | The structured decision: `use_tool`, `respond`, `handoff` |
| `responder.md` | How the final message is written |
| `calificar.md` | Lead qualification (intention, criteria, score, temperature) |
| `agendar.md` | Appointment scheduling from free text |
| `consultar-erp.md` | Stock, price, order and balance answers, always naming the data source |
| `seguimiento.md` | The 24 h / 3 d / 7 d follow-up ladder (the step messages live in its front matter) |
| `verificar.md` | What to do when a tool result is not usable |
| `resumir-handoff.md` | The handoff summary the salesperson reads |

A template is YAML front matter plus a body:

```markdown
---
name: consultar-erp
description: Cómo responder stock, precios, pedidos y saldos con el dato del ERP y su fuente.
variables:
  - consulta
  - objeto
  - dato
  - fuente
---

Dato del sistema para {{ objeto }}: {{ dato }}
Fuente: {{ fuente }}
```

Rules the loader enforces (`agent/prompts.py`):

- `name` must match the file name, `description` is required and `variables` lists every
  placeholder the body uses — no more, no less — so the folder cannot drift.
- Placeholders use dotted paths for the business file: `negocio.nombre`, `negocio.tono`,
  `negocio.politicas`, `negocio.servicios`, `negocio.puede_prometer`, `negocio.deriva`,
  `negocio.horarios`, `negocio.archivo`… (`agent/prompts.py::business_variables` lists them
  all with their exact names).
- A sequence value renders as a bullet list, a mapping as `- key: value`, and a line whose
  placeholders are all empty disappears with the heading above it. That is how a template
  covers sections that only exist sometimes; never write conditionals in a template.
- `render(name, **variables)` raises `PromptError` naming the template and the variable when
  a value is missing, and also when the template is unknown.

To add a template: create `prompts/<nombre>.md` with the front matter above, then render it
from the component that needs it (`service = PromptLibrary.load(prompts_dir(settings))` gives
it to `build_agent_service`; a test in `tests/unit/agent/test_prompts.py` renders every
shipped template with realistic values).

`PROMPTS_DIR` defaults to `prompts` next to `BUSINESS_CONFIG_DIR`, and the folder is loaded
once by `build_agent_service`: a broken template stops the deployment at startup, and a
change needs the worker (and the API) restarted to take effect.

## Adding an adapter

1. Pick the port and implement its protocol (`@runtime_checkable`, so
   `isinstance(adapter, Port)` is part of the contract).
2. Create `src/agent_kit/adapters/<port>/<name>/` with the adapter and a package init
   module that exports it. Import only `agent_kit.domain`, `agent_kit.ports`,
   `agent_kit.config` — and pass shared clients in as arguments.
3. Add the selector value in `src/agent_kit/config.py` (an enum value plus the
   credential check in `_check_selected_adapters_are_configured`) and document the
   variables in `config/env.example`.
4. Wire it in `src/agent_kit/composition.py::build_ports`.
5. Prove it with the conformance suite: import the matching `check_*` function from
   `tests/contract/suite.py` and call it from your own test, the way
   `tests/contract/test_memory_conformance.py` does:

```python
from tests.contract import suite as conformance


async def test_crm_conformance() -> None:
    await conformance.check_crm(MyNewCRM())
```

The suite covers `check_channel_gateway`, `check_inbox`, `check_crm`, `check_erp`,
`check_calendar`, `check_knowledge_base`, `check_conversation_store`, `check_queue`,
`check_audit_log`, `check_approval_store`, `check_scheduler` and `check_notifier`. Its
assumptions: storage starts empty for the ids you pass in, `LookupError` for unknown ids,
`ack` drops the in-flight batch, `requeue` restores it, and `Scheduler.due` claims each
job at most once.
