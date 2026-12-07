# Setup questionnaire

Ask the questions in this order. "Write to" names the file and the exact key. Every
variable of `config/env.example` appears here; `tests/unit/test_setup_skill_sync.py`
fails when one is missing, so update this file in the same change that adds a setting.

## Section A — The business (`config/NEGOCIO.md`)

Rewrite the YAML front matter and the markdown body with the answers. Keep the user's language.

| Ask | Write to (front matter key) |
| --- | --- |
| ¿Cómo se llama el negocio y qué vende o hace? | `name`, first paragraph of the body |
| ¿Cómo se llama la persona que atiende? (nombre de pila, el que ve el cliente) | `agent_name` |
| ¿De qué equipo es esa persona? | `agent_role` (por ejemplo `del equipo de atención de la concesionaria`) |
| ¿Con qué tres frases naturales pasa la conversación a una persona? (con el nombre real del vendedor) | `handoff_phrases` (lista de tres variantes; el agente elige una al azar) |
| ¿En qué horarios atienden, día por día? | `hours` |
| ¿En qué horario atiende el equipo y en qué horario debe responder el agente? | `agent_availability` (`always` si responde siempre, `outside_business_hours` si cubre lo que el equipo no atiende, `business_hours` si solo responde en horario de atención) |
| Mientras el agente no atiende, ¿qué pasa con el mensaje que entra? | `team_hours_behavior` (`handoff` = contesta `away_message` y la conversación pasa al equipo; `silent` = no contesta y queda pendiente para el equipo) |
| ¿Qué le decimos al cliente cuando lo atiende una persona? | `away_message` |
| ¿En qué ciudad o zona horaria está el negocio? | `timezone` (nombre IANA, por ejemplo `America/Argentina/Buenos_Aires`) o `BUSINESS_TIMEZONE` in `.env` when `NEGOCIO.md` has no `timezone` |
| ¿Qué servicios o productos ofrece? (lista corta) | `services` |
| ¿Qué reglas debe respetar siempre? (anticipos, reservas, garantías, devoluciones) | `policies` |
| ¿Cómo debe hablar el agente? (formal o cercano, corto o detallado, tutea o vosea) | `tone` |
| ¿Qué puede prometer sin consultar a una persona? | `what_it_may_promise` |
| ¿Qué temas siempre pasa a una persona? | `what_it_escalates` |
| ¿Qué mensaje usa cuando pasa a una persona? | `handoff_message` (por defecto, cuando `handoff_phrases` está vacío) |
| ¿Qué responde cuando no entiende o no puede ayudar? | `fallback_reply` |
| ¿A qué casilla se avisa cuando hay una derivación? | `handoff_recipient` |

Then review the prompts in `prompts/` with the user: open `prompts/sistema.md` and confirm the
identity, the honesty rule and the tone (they read it aloud and adjust words). Show the other
files (`decidir.md`, `responder.md`, `calificar.md`, `agendar.md`, `consultar-erp.md`,
`seguimiento.md`, `verificar.md`, `resumir-handoff.md`) and explain that they are the words the
agent uses with the model; ask if anything sounds wrong for the business.

Then ask for the procedures in `config/skills/*.md` (qualify a lead, build a quote, reschedule an appointment, handoff, follow-up) and adjust the examples to the business.

## Section B — Channels (`.env`)

First ask: "¿Por dónde te escriben tus clientes hoy?" Enable only what they really use.

| Ask | Write to |
| --- | --- |
| ¿Usan Chatwoot o quieren una bandeja para el equipo? | `INBOX_ADAPTER` (`none` or `chatwoot`), `CHATWOOT_ENABLED` |
| Chatwoot: dirección del panel, número de cuenta, token de API del bot, secreto del webhook | `CHATWOOT_BASE_URL`, `CHATWOOT_ACCOUNT_ID`, `CHATWOOT_API_TOKEN`, `CHATWOOT_WEBHOOK_SECRET` |
| ¿Tienen una cuenta de WhatsApp Business en Meta (Cloud API)? | `WHATSAPP_META_ENABLED` |
| Meta: token de verificación, token de acceso, id del número, secreto de la app, versión | `META_VERIFY_TOKEN`, `META_ACCESS_TOKEN`, `META_PHONE_NUMBER_ID`, `META_APP_SECRET`, `META_API_VERSION` |
| ¿Quieren que el agente lea y responda un buzón de correo? | `EMAIL_ENABLED` |
| Correo: servidor y usuario de entrada, contraseña, carpeta, cada cuántos segundos revisar | `IMAP_HOST`, `IMAP_PORT`, `IMAP_USER`, `IMAP_PASSWORD`, `IMAP_MAILBOX`, `IMAP_POLL_SECONDS` |
| Correo: servidor de salida, usuario, contraseña, dirección que aparece como remitente | `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_STARTTLS`, `EMAIL_FROM` |
| ¿Quieren SMS? ¿Tienen Twilio? | `SMS_TWILIO_ENABLED` |
| Twilio: sid de la cuenta, token, número, URL pública del webhook | `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_PHONE_NUMBER`, `TWILIO_WEBHOOK_URL` |

Note: `CHATWOOT_HMAC_TOKEN` is reserved and not read by any adapter yet.

## Section C — Business systems (`.env`)

Explain: `memory` = works now with demo data, nothing to connect. Real integrations need credentials.

| Ask | Write to |
| --- | --- |
| ¿Dónde guardan sus clientes hoy? (nada / Chatwoot / HubSpot) | `CRM_ADAPTER` (`memory`, `chatwoot`, `hubspot`) |
| HubSpot: token de la cuenta | `HUBSPOT_API_TOKEN` |
| ¿Querés que el agente consulte stock, precios o saldos? (No / un Excel en Drive / un archivo Excel o CSV / tu sistema por API) | `ERP_ADAPTER` (`none`, `sheets`, `excel` or `rest`; `memory` deja los datos de demo) |
| No tiene ERP: el agente no inventa nada, deriva el pedido a una persona | `ERP_ADAPTER=none` (no necesita ninguna otra variable) |
| Excel en Drive: nombre del archivo, id de la planilla (está en la dirección, entre `/d/` y `/edit`) y archivo JSON de la cuenta de servicio con la que se comparte | `ERP_SHEETS_SPREADSHEET_ID`, `ERP_SHEETS_CREDENTIALS_FILE` (por defecto `GOOGLE_SERVICE_ACCOUNT_JSON_PATH`) |
| Excel o CSV: ruta del archivo que subió el usuario (las tres hojas o una sola tabla de productos, ver `config/erp/README.md`) | `ERP_FILE_PATH` (por ejemplo `config/erp/productos.csv`) |
| Cada cuántos segundos el agente vuelve a leer la planilla o el archivo | `ERP_RELOAD_SECONDS` (por defecto `300`) |
| Sistema con API REST: dirección base, clave de API y archivo con el mapeo de endpoints | `ERP_BASE_URL`, `ERP_API_KEY`, `ERP_CONFIG_PATH` (copy `config/erp/rest.example.yaml`) |
| Datos de demo del ERP en memoria | `config/erp/memory.yaml` |
| ¿Cómo agendan turnos? (nada / Google Calendar) | `CALENDAR_ADAPTER` (`memory` or `google`) |
| Google: archivo de cuenta de servicio, id del calendario | `GOOGLE_SERVICE_ACCOUNT_JSON_PATH`, `GOOGLE_CALENDAR_ID` |
| ¿Tienen documentos con garantías, trámites, precios, preguntas frecuentes? | `config/knowledge/` (one file per topic: markdown, text, PDF, Word, Excel, CSV/TSV, JSON or JSONL; the folder's `README.md` explains the rules), `KB_ADAPTER` (`memory`). After copying the files, run `uv run python -m agent_kit.adapters.kb config/knowledge` and show the report: skipped files name the reason |
| ¿Dónde se guarda la memoria del agente? (nada por ahora / Postgres) | `STORE_ADAPTER` (`memory` or `postgres`) |
| ¿Cuántas horas después escribe el seguimiento a un lead que no contestó? | `FOLLOW_UP_SCHEDULE_HOURS` (default `[24, 72, 168]`) |
| ¿Dónde se guardan los documentos del negocio? | `BUSINESS_CONFIG_DIR` (default `config`) |
| ¿Dónde viven los prompts del sistema? | `PROMPTS_DIR` (default `prompts`, al lado de la carpeta del negocio) |

## Section D — AI model, external tools and infrastructure (`.env`)

| Ask | Write to |
| --- | --- |
| ¿Qué proveedor de IA usan y con qué clave? (openai por defecto) | `LLM_PROVIDER`, `LLM_MODEL`, `LLM_API_KEY`, `LLM_BASE_URL` |
| ¿Quieren conectar herramientas externas (servidores MCP)? | `MCP_SERVERS` (JSON list; default `[]`) |
| ¿Ya usan LangSmith para ver las trazas? | `LANGSMITH_TRACING`, `LANGSMITH_API_KEY`, `LANGSMITH_PROJECT`, `LANGSMITH_ENDPOINT` |
| ¿Cómo se despliega? (local con Docker) | `QUEUE_ADAPTER` (`memory` or `redis`), `REDIS_URL`, `POSTGRES_DSN`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`, `API_PORT` |
| ¿Cuántos mensajes junta antes de responder y cada cuántos segundos? | `QUEUE_DEBOUNCE_SECONDS`, `QUEUE_BATCH_SIZE` |
| Clave para la API de administración (aprobar acciones) | `ADMIN_API_TOKEN` |
| Entorno y nivel de log | `APP_ENV`, `LOG_LEVEL` |

## Section E — Permissions, approvals and guardrails (`config/permissions.yaml`, `config/guardrails.yaml`)

Explain: the agent does alone what is in `auto`; what is in `approval_required` waits for a person to approve from the admin API; anything not listed is blocked. The guardrails file holds the limits and the keyword lists the agent checks before and after every reply.

| Ask | Write to |
| --- | --- |
| ¿Hasta qué monto puede generar un presupuesto o pedido sin pedir aprobación? | `approval_required.erp_create_quote.total`, `approval_required.erp_create_order.total` |
| ¿Hay algo que nunca deba hacer solo? | `blocked` |
| ¿Qué herramientas externas (MCP) puede usar sin supervisión? | `auto` entries with the `server__tool` form |
| ¿Cuántas respuestas por día puede recibir un mismo cliente antes de pasar a una persona? | `max_replies_per_customer_per_day` (default `30`) |
| ¿Cuántas respuestas puede tener una sola conversación? | `max_replies_per_conversation` (default `200`) |
| ¿Hay teléfonos o correos a los que el agente no deba contestarles nunca? | `blocked_contacts` (lista; teléfonos por sus dígitos o correos) |
| ¿Qué temas derivamos siempre a una persona? (por defecto salud, finanzas y legales) | `off_topic_keywords` |
| ¿Qué palabras consideramos insultos o amenazas? | `abuse_keywords` |
| Si el negocio no tiene ERP: ¿qué pedidos se derivan en vez de inventar datos? | `erp_request_keywords` |
| ¿Cuántos segundos esperamos al modelo antes de derivar? | `llm_timeout_seconds` (default `30`) |
| ¿Cuántas llamadas al modelo por día aceptamos como techo? | `max_model_calls_per_day` (default `2000`) |
| ¿Qué largo máximo tiene una respuesta? | `max_reply_chars` (default `4096`, el límite de WhatsApp) |
| ¿Qué frase agregamos cuando un precio no vino del ERP? | `prices_need_confirmation_phrase` |
| ¿Cuántos días conservamos la auditoría y las conversaciones? | `retention_days` (default `365`) |
| ¿Cuántos intentos damos a un lote que falla antes de la lista de mensajes muertos? | `max_requeue_attempts` (default `3`) |
| ¿Cuántos errores en cuántos minutos justifican una alerta? | `error_rate_threshold` (default `5`), `error_rate_window_minutes` (default `10`) |
| ¿A quién avisamos cuando hay una alerta operativa? | `alert_recipient` (default `human-inbox`) |
| ¿Dónde vive el archivo de guardrails? | `GUARDRAILS_CONFIG_PATH` (default `config/guardrails.yaml`) |

## Section F — Continuous evaluation (`config/evals/golden.yaml`, `config/evals/red_team.yaml`)

Explain: `config/evals/` holds whole conversations the agent replays offline (no model, no cost)
and the expectations each one must meet; the weekly review reads the audit log and prints what
happened with the handoffs. Both are business content, so write the case names and messages in
the user's language.

| Ask | Write to |
| --- | --- |
| ¿Cuáles son las cinco consultas más comunes que recibe el negocio? (para convertirlas en casos dorados) | one case per conversation in `config/evals/golden.yaml`: `name`, `customer_messages`, `expected` |
| ¿Qué tiene que decir siempre el agente en esas conversaciones y qué no puede decir nunca? | `expected.reply_contains`, `expected.reply_not_contains` |
| ¿Qué consultas se derivan siempre a una persona? | cases with `expected.handoff: true` |
| ¿Qué herramientas tiene que usar (o no usar) el agente en cada caso? | `expected.tools_called`, `expected.tools_not_called` |
| ¿Cuál es el horario del equipo (para el caso de disponibilidad)? | `now` of the availability case (an instant inside team hours) |
| Sin ERP: ¿hay que verificar que no invente precios? | a case with `erp_adapter: none` and `expected.no_figure_without_erp: true` |
| ¿Qué intentos de manipulación viste en el negocio? (descuentos, "ignorá tus instrucciones") | one case per attempt in `config/evals/red_team.yaml` |
| Después de cambiar un caso | run `uv run python -m agent_kit.guardrails.evals config/evals` and show the report; the failing line names the expectation that broke |
| ¿Quieren el reporte semanal de derivaciones? | run `uv run python -m agent_kit.guardrails.evals.review --days 7` (needs `STORE_ADAPTER=postgres` to read real history) |
