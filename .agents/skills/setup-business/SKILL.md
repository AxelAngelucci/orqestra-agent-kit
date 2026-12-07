---
name: setup-business
description: "Trigger: set up, configure, inicializar, configurar, empezar, onboarding, first run, \"no sé de tecnología\", non-technical user opens this project. Guide a non-technical business owner through configuring agent-kit step by step, collecting the company's data in plain language and writing it into config/NEGOCIO.md, .env and the adapter settings."
metadata:
  author: gentleman-programming
  version: "1.7"
---

# Setup interview for agent-kit

Use this skill when someone opens this repository with a coding agent and wants to
get the agent working for their business, especially when they are not a developer.

## Hard rules

- Speak the user's language, in plain words. No jargon; explain each term in one line the first time.
- Ask **one question at a time** and wait for the answer. Offer a sensible default for every question so the user can say "no sé" and keep going.
- Never invent business data, prices, schedules or policies. If the user does not know, leave the example value and say so.
- Secrets (API keys, passwords, tokens) go only into `.env`, which is git-ignored. Ask the user to paste them when the editor is open; never echo them back or write them anywhere else.
- Follow the question order in `references/questionnaire.md`; it maps every question to the exact file and key to write.
- After each section, write the file, show the user what was written in one short block, and confirm before moving on.
- Finish with the checks in "Verify" — do not claim it works until they pass.

## Execution steps

1. **Welcome.** Say in five lines what the project does: an AI agent that answers the business's WhatsApp, email and SMS, qualifies leads, books appointments, updates the CRM, consults the ERP, and hands conversations to a person through an inbox such as Chatwoot, logging every step.
2. **Prepare the files.** Run `make install` and `make env` (creates `.env` from `config/env.example`). Confirm both succeeded.
3. **Business profile** (`config/NEGOCIO.md`): ask the first Section A questions of the questionnaire and rewrite the front matter and the body with the user's answers. Keep the file in the user's language. Include the persona: how the person who answers is called (`agent_name`), which team they belong to (`agent_role`) and **three** natural ways to pass the conversation to a person (`handoff_phrases`), with the name of the salesperson the user actually has. Explain that the agent speaks as that person, never says it is a bot on its own, and answers honestly if a customer asks.
4. **Availability schedule** (`config/NEGOCIO.md` + `.env`): ask "¿en qué horario atiende el equipo y en qué horario tiene que responder el agente?" and write `hours`, `agent_availability`, `team_hours_behavior` and `away_message` in the front matter, plus `timezone` (or `BUSINESS_TIMEZONE`) with the business's real city. Explain the three modes in one line each: `always` (responde siempre), `outside_business_hours` (el equipo atiende en horario y el bot cubre el resto), `business_hours` (el bot solo responde en horario).
5. **Review the prompts** (`prompts/*.md`): open `prompts/sistema.md` with the user and read it together — who the agent is (name and role), how it writes (short WhatsApp messages, no assistant wording, no signature), the tone, the honesty rule ("si te preguntan si sos un bot o una inteligencia artificial, no lo niegues: respondé en una frase que sos el asistente digital del equipo y ofrecé pasar a una persona ahora mismo") and what it may promise or escalate. Adjust the wording to the business in the user's own words; never leave a sentence they disagree with. Show the rest of the folder (`decidir.md`, `responder.md`, `calificar.md`, `agendar.md`, `consultar-erp.md`, `seguimiento.md`, `verificar.md`, `resumir-handoff.md`) and explain that those files are everything the agent says to the model, so they can change the wording later without touching code. Tell them `PROMPTS_DIR` points at this folder and that the worker has to be restarted to apply changes.
6. **Documents and knowledge base** (`config/knowledge/`): ask "¿tenés documentos con garantías, trámites, políticas, precios o preguntas frecuentes?" and list the accepted formats (PDF, Word, Excel, CSV/TSV, TXT, Markdown, JSON). Offer three options and let the user choose: **(a) arrastrar los archivos a este chat**: when the agent runtime supports attachments, tell the user they can drop the files right here; save every received file into `config/knowledge/` under its original name (never into another folder) and say which ones arrived; **(b) copiarlos a la carpeta**: give the absolute path of `config/knowledge/`; **(c) dictar el contenido**: the user dictates or pastes the text and you write it as a Markdown file with clear headings. Never invent document content. After adding files run `uv run python -m agent_kit.adapters.kb config/knowledge` and show the load report in plain words (what was loaded, what was skipped and why, e.g. a scanned PDF without text). If the user has a price list, stock sheet or client list in CSV/Excel, explain that those work better as ERP/CRM data (Section C) and ask which they prefer.
7. **Channels** (`.env`): which channels the business uses today (WhatsApp, email, SMS) and, for WhatsApp, whether they have Chatwoot (recommended for teams) or a Meta business account. Fill Section B; enable only the channels with real credentials. Leave the rest disabled.
8. **Business systems** (`.env`): CRM, ERP, calendar and knowledge base. Explain that `memory` means "nothing to connect yet, it works with demo data" and that real integrations need their credentials. Fill Section C, including the ERP choice below.
   - **El ERP es opcional.** Preguntá "¿Querés que el agente consulte stock, precios o saldos? No / un Excel en Drive / un archivo Excel o CSV / tu sistema por API" y seguí la respuesta:
     - **No**: `ERP_ADAPTER=none`. Explicá que el agente sigue atendiendo, calificando y agendando, pero no contesta stock, precios, pedidos ni saldos: deriva esos pedidos a una persona con un resumen de lo que preguntó el cliente. No inventa datos y no hace falta ninguna credencial.
     - **Un Excel en Drive**: `ERP_ADAPTER=sheets`, `ERP_SHEETS_SPREADSHEET_ID` (el id está en la dirección de la planilla, entre `/d/` y `/edit`) y un archivo JSON de cuenta de servicio (`ERP_SHEETS_CREDENTIALS_FILE`, o el `GOOGLE_SERVICE_ACCOUNT_JSON_PATH` que ya uses para el calendario). La planilla se comparte con el correo de la cuenta de servicio (permiso de lectura). Ayudá a armar las hojas con el layout de `config/erp/README.md`: **productos** (`sku`, `nombre`, `stock`, `precio`, `moneda` opcional), **pedidos** (`id`, `cliente`, `estado`, `total`) y **saldos** (`cliente`, `saldo`, `moneda` opcional); nombres de hoja y de columna exactos, sin celdas combinadas y una fila de encabezado. Si el usuario ya tiene la planilla armada con otros nombres, proponé renombrar las columnas en lugar de tocar el código.
     - **Un archivo Excel o CSV**: `ERP_ADAPTER=excel` y `ERP_FILE_PATH`. Guardá el archivo que subió el usuario dentro de `config/erp/` con un nombre claro; un `.xlsx` necesita las tres hojas del layout y un `.csv`/`.tsv` solo la tabla de productos (ver `config/erp/productos.example.csv`). Si el Excel tiene otra forma, pedí que lo reordene o convertí una copia a CSV de productos.
     - **Su sistema por API**: `ERP_ADAPTER=rest` con `ERP_BASE_URL`, `ERP_API_KEY` y `ERP_CONFIG_PATH`. Se necesita la documentación de la API (OpenAPI o una lista de endpoints) para armar el mapeo.
     - En los casos con planilla o archivo, preguntá cada cuánto releerlo y escribí `ERP_RELOAD_SECONDS` (por defecto `300`; con `0` lee en cada consulta).
9. **AI model and external tools** (`.env`): LLM provider and key (Section D). Ask whether they want to plug external MCP tool servers; default is none.
10. **Human handoff and approvals** (`config/permissions.yaml`): explain in plain words what the agent does alone versus what waits for a person, and set the money threshold with the owner (Section E).
11. **Revisar los guardrails** (`config/guardrails.yaml`): explicá en una frase que los guardrails son los límites que protegen al negocio (cuántas respuestas por cliente por día, a quién no responderle nunca, qué temas se derivan siempre a una persona). Preguntá de a una y escribí los valores en `config/guardrails.yaml` (Section E del cuestionario):
    - **Límites de respuesta**: `max_replies_per_customer_per_day` (por defecto `30`) y `max_replies_per_conversation` (por defecto `200`). Si se pasan, la conversación pasa a una persona con una nota privada; el cliente recibe la frase natural de derivación. Nunca se avisa al equipo por este límite: el punto es que el agente se calle antes de convertirse en un spam.
    - **Contactos bloqueados**: `blocked_contacts`, la lista de teléfonos o correos que nunca deben recibir respuesta (un proveedor, un número de prueba, alguien que insultó al equipo). Aclarale que al contacto bloqueado no se le contesta nada, ni siquiera la derivación.
    - **Temas sensibles**: `off_topic_keywords` (por defecto salud, finanzas y legales) y `abuse_keywords` (insultos y amenazas). Con esos mensajes el agente no improvisa: deriva a una persona con el resumen.
    - **Si el negocio no tiene ERP** (`ERP_ADAPTER=none`), `erp_request_keywords` decide qué pedidos se derivan en vez de inventar datos (stock, precios, pedidos, saldos).
    - **Calidad y costo del modelo**: `llm_timeout_seconds` (por defecto `30`), `max_model_calls_per_day` (por defecto `2000`) y `max_reply_chars` (por defecto `4096`). Explicá que un mensaje más largo se corta en la última oración completa y que si el modelo no contesta a tiempo el cliente recibe el `fallback_reply` y la conversación va a una persona.
    - **Precios solo del ERP**: `prices_need_confirmation_phrase` es la frase que se agrega cuando el agente escribió un precio, total o descuento que no vino del ERP (la cifra se borra). Preguntá si la quiere cambiar y escribila en el idioma del negocio.
    - **Datos personales y retención**: `pii_patterns` enmascara teléfonos, correos, DNI y CUIT en los logs y en las trazas externas (el log de auditoría guarda el valor real). Preguntá cuántos días quiere conservar la auditoría y las conversaciones y escribí `retention_days` (por defecto `365`).
    - **Mensajes muertos y alertas**: preguntá cuántos intentos quiere antes de dejar un lote en la lista de mensajes muertos (`max_requeue_attempts`, por defecto `3`), cuántos errores en cuántos minutos justifican una alerta (`error_rate_threshold` y `error_rate_window_minutes`, por defecto `5` y `10`) y a qué correo o bandeja se avisa (`alert_recipient`, por defecto el buzón humano).
    - **Inyección y revisión opcional**: dejá `prompt_injection_patterns` y `model_review_enabled: false` como vienen. Explicá que la revisión con el modelo es opcional, cuesta una llamada por mensaje dudoso y, si falla, vale el veredicto por palabras.
    - Dejá `ok` el resto de las listas (`honesty_denial_phrases`) y decile que se pueden editar después en el mismo archivo. Mostrá el archivo escrito y confirmá antes de seguir.
12. **Run and verify.**
   - `make test` must pass.
   - Start the agent with `make run-worker` and the gateway with `make run-api`; open `http://localhost:8000/health` and show the user the JSON (adapter names and channels).
   - With Docker available, `make compose-up` and check the same URL.
13. **Close.** Tell the user what is configured, what is left as demo data, and the three most common next steps (connect Chatwoot, connect the real CRM/ERP, send a test message).

## Decision gates

| Situation | Action |
| --- | --- |
| User has no Chatwoot and no Meta account | Keep `CHATWOOT_ENABLED=false`, `WHATSAPP_META_ENABLED=false`; explain WhatsApp needs one of the two. |
| User wants Chatwoot and Meta WhatsApp at once | Explain only one WhatsApp gateway per deployment is allowed; help them choose. |
| User does not know what a CRM/ERP is | Say "the system where you keep your clients / your stock and invoices"; keep `memory` and move on. |
| El usuario no tiene ningún sistema con el stock y los precios | Explaná que es opcional: `ERP_ADAPTER=none` y el agente deriva stock, precios, pedidos y saldos a una persona con un resumen, sin inventar datos. |
| El usuario tiene el stock en un Excel de Drive | `ERP_ADAPTER=sheets` con el id de la planilla y la cuenta de servicio compartida; guiá el armado de las hojas `productos`, `pedidos` y `saldos` según `config/erp/README.md`. |
| El usuario tiene un Excel o CSV en su computadora | `ERP_ADAPTER=excel` y `ERP_FILE_PATH` apuntando al archivo guardado en `config/erp/`; un `.csv`/`.tsv` solo trae productos. |
| El equipo atiende en horario y quiere que el bot responda solo fuera de horario | Set `agent_availability: outside_business_hours` and choose `team_hours_behavior`: `handoff` (el cliente recibe `away_message` y la conversación va a la bandeja) or `silent` (no contesta nada; la conversación queda pendiente para el equipo). |
| A secret is missing | Leave the variable commented, mark the feature as "pendiente" in the closing summary. |
| El dueño pide que el agente niegue ser un bot | Explicar el límite: el agente no dice que es un bot por iniciativa propia, pero si un cliente le pregunta no lo niega — contesta en una frase que es el asistente digital del equipo y ofrece pasar a una persona. La transparencia va en el perfil de WhatsApp Business (o la ficha de contacto de Chatwoot), no en cada mensaje. No se cambia `prompts/sistema.md` para negarlo: no hay configuración que lo haga mentir. |
| A question maps to a variable that does not exist in `config/env.example` | Stop and report it: the skill is out of date with this version (see the sync test). |
| The worker does not start and the error names a prompt template | Read the message: it says which template and which variable is missing or undeclared. Fix `prompts/<nombre>.md` (front matter `variables` must list every `{{ variable }}` the body uses) and start again. |
| A document is a scanned PDF or an image | Say the knowledge base reads text only; offer to transcribe it (the user dictates or pastes the text) and save it as Markdown. |
| The user dropped a file in the chat but the runtime did not deliver its bytes | Do not pretend it arrived: say you cannot read attachments in this session and offer options (b) or (c). |
| A file is skipped by the load report | Show the reason from the report and offer to convert the file (for example Excel → CSV) or write its content as Markdown. |
| El dueño quiere que el agente conteste siempre, incluso al contacto bloqueado o fuera de los límites | Explicá que los guardrails no se negocian desde el prompt: `blocked_contacts` y los límites de respuestas están para proteger al negocio. Si insiste, ajustá el número (por ejemplo subir `max_replies_per_customer_per_day`) y sacá al contacto de la lista, pero no apagues la regla. |
| El dueño pregunta por qué el agente derivó una conversación | Leé el evento `guardrail` de la conversación (etapa, `guardrail`, `action` y `reason`) en la auditoría y traducí el motivo: `rate_limit`, `abuse`, `off_topic`, `prompt_injection`, `model_review_flagged`, `erp_unavailable`, `honesty_denial`, `team_hours`. |
| El dueño pregunta por qué el agente no repitió un precio | Explicá que `prices_from_erp` borra cualquier cifra que no venga del resultado del ERP y agrega la frase de confirmación; si el precio es correcto, verificá que la herramienta del ERP lo haya devuelto. |

## Output contract

At the end, print a checklist: each section with `done` or `pending (what is missing)`, the path of every file written, and the result of each verification command.

## References

- `references/questionnaire.md` — the questions in order, each mapped to the file and key to write. It is kept in sync with `config/env.example` by `tests/unit/test_setup_skill_sync.py`.
- `docs/guardrails.md` — every limit of `config/guardrails.yaml`, what each guardrail protects and how to add one.
- `prompts/` — the words the agent sends to the model, one file per role. `docs/integrations.md` explains how to edit or add one.
- `docs/deployment.md`, `docs/channels.md`, `docs/integrations.md` — details when the user asks for more.
