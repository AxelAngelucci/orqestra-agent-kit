# Channels

Four channel adapters ship with the boilerplate. All of them implement the same port,
so the rest of the application does not know (or care) which transport a conversation
arrived on.

```python
class ChannelGateway(Protocol):
    channel: Channel

    async def parse_inbound(
        self, payload: bytes, headers: dict[str, str]
    ) -> InboundMessage | None: ...
    async def send(self, ref: ConversationRef, text: str) -> None: ...
```

`parse_inbound` returns `None` — never an exception — for anything that is **not a new
customer message** (delivery receipts, status callbacks, the account's own echo,
automated mail, duplicates). Header lookup is case-insensitive in every adapter.

## Disclosure

Transparency belongs to the business profile, not to every message. The business states
in its WhatsApp profile description — and in the Chatwoot contact card when Chatwoot is
used — that first contact is answered by the team's digital assistant. That is enough:
the agent does not announce it in every reply.

The agent never denies being an AI. When a customer asks directly, `prompts/sistema.md`
tells it to answer in one sentence that it is the team's digital assistant and to offer
to pass the conversation to a person right away, then keep helping. No key in
`config/NEGOCIO.md` — `agent_name`, `agent_role`, `handoff_phrases`, `handoff_message` —
can switch that rule off; a deployment that wants an agent which lies about what it is
is out of scope.

Handoff wording also comes from the business file: `handoff_phrases` lists the natural
variants (`"Te paso con mi compañero Nicolás, que ya está al tanto de lo que charlamos."`)
that `AgentService.handoff_phrase` picks from at random, and `handoff_message` is the
fallback when the list is empty. The private note the team reads is always the summary
rendered from `prompts/resumir-handoff.md`, never the customer-facing phrase.

## How a channel is wired

1. `gateway/app.py` exposes `POST /webhooks/{channel}` and `GET /webhooks/{channel}`.
   The path segment is a `Channel` value; a channel that is not in `Ports.channels`
   answers `404 channel is not enabled: <name>`.
2. `POST` reads the raw body, calls `parse_inbound(raw_body, headers)` and enqueues the
   result. It always answers quickly: an empty `200` body for WhatsApp (Meta retries
   anything else) and `{"status": "ok"}` for the other channels. A payload that fails
   verification is dropped, not retried.
3. `GET` calls the optional `verify_challenge(headers, query_params)` attribute when the
   gateway defines it (`MetaWhatsAppGateway` does), answers `404` when it does not, and
   `403` when the challenge is refused.
4. Outbound replies go through `ports.gateway_for(ref.channel).send(ref, text)` from the
   worker.
5. Email is the exception: it has no push webhook, so `Worker.run_once` polls the mailbox
   through `EmailPoller` and enqueues what it finds.

## Adding a channel

1. **Pick the transport.** If it is one of `whatsapp`, `email` or `sms`, `domain/channel.py::Channel`
   already has it. A new transport (for example Telegram) needs a new `Channel` value.
2. **Write the adapter** under `src/agent_kit/adapters/channels/<name>/`:
   - `channel = Channel.<value>`;
   - `parse_inbound` verifies the signature **before** parsing, and fails closed when the
     secret is missing;
   - `send` raises on transport errors so the worker requeues the batch;
   - add `verify_challenge` when the provider uses a `GET` handshake.
   The adapter may import `agent_kit.domain`, `agent_kit.ports` and `agent_kit.config`
   only — never another adapter (a shared REST client is passed in, as
   `ChatwootWhatsAppGateway` does with `ChatwootClient`).
3. **Add the settings** (`config.py`): credentials as `OptionalSecret`, a
   `<name>_enabled: bool` toggle, and a `_require(...)` branch in
   `_check_selected_adapters_are_configured` so a half-configured channel fails at
   startup. Document the variables in `config/env.example`.
4. **Wire it in the composition root** (`src/agent_kit/composition.py::build_ports`):
   when the toggle is on, construct the gateway and put it in
   `Ports(channels={Channel.<value>: gateway, ...})`. Nothing in `gateway/app.py`,
   `worker/runtime.py` or the agent core changes.
5. **Test it**: the port conformance check
   (`tests/contract/suite.py::check_channel_gateway`) plus a signed/unsigned payload pair,
   as `tests/unit/adapters/test_channels_*.py` do.

Constraint worth knowing: a deployment serves **one WhatsApp gateway**. Enabling both
`CHATWOOT_ENABLED` and `WHATSAPP_META_ENABLED` is rejected at wiring time
(`one WhatsApp gateway per deployment`), because both would claim `Channel.WHATSAPP`.

## Chatwoot WhatsApp (AgentBot)

Chatwoot owns the WhatsApp connection; the agent is registered as the inbox's
**AgentBot** and receives one signed webhook per customer message.

| Variable | Meaning |
|---|---|
| `CHATWOOT_ENABLED=true` | Enables the WhatsApp gateway through Chatwoot |
| `CHATWOOT_BASE_URL` | Chatwoot root, e.g. `https://chatwoot.example.com` |
| `CHATWOOT_ACCOUNT_ID` | Account that owns the inbox (also the `channel_account_id` of the conversation key) |
| `CHATWOOT_API_TOKEN` | Agent-bot access token (Chatwoot returns it when the AgentBot is created) |
| `CHATWOOT_WEBHOOK_SECRET` | Secret Chatwoot signs deliveries with; empty means "nothing passes" |
| `CHATWOOT_HMAC_TOKEN` | Reserved for the deployment's own HMAC use (env template only) |
| `INBOX_ADAPTER=chatwoot` | Turns on the `Inbox` port (handoff, notes, labels) |

Setup: deploy Chatwoot separately ([../deploy/chatwoot/README.md](../deploy/chatwoot/README.md)),
connect the WhatsApp inbox, create an AgentBot of type *webhook* whose `outgoing_url` is
`https://<agent-host>/webhooks/whatsapp`, and copy its access token into
`CHATWOOT_API_TOKEN`. The Chatwoot client authenticates with both
`api_access_token: <token>` and `Authorization: Bearer <token>`, so it works with agent-bot
tokens and with user tokens from Chatwoot v4.19.0 onwards.

Behaviour of `adapters/inbox/chatwoot/gateway.py`:

- Signature: `X-Chatwoot-Signature: sha256=<hex>` = HMAC-SHA256 over
  `"{X-Chatwoot-Timestamp}.{raw_body}"`. Both headers are required: a delivery with no
  timestamp is rejected (otherwise a captured delivery could be replayed forever), the
  timestamp must be epoch seconds no more than `MAX_SKEW_SECONDS` (300 s) from the local
  clock, and an empty secret never verifies. Comparison is `hmac.compare_digest` over
  bytes, so a non-ASCII header fails instead of raising.
- Only `message_created` deliveries with `message_type in {"incoming", "0"}`, not
  `private`, and a conversation status outside `{open, resolved, snoozed}` become
  messages — that is the bot-owns-it check.
- `conversation_status_changed` deliveries are mirrored into the `ConversationStore` and
  produce no message, so a human opening the conversation stops the bot without extra
  API calls.
- Audio and image attachments are mapped; Chatwoot's `transcribed_text` (audio) and the
  message content (image caption) become the message text when `content` is empty.
- Replies are posted as outgoing messages on the same conversation, so agents see them
  in the Chatwoot UI.
- Handoff (`persona`) uses `POST /conversations/{id}/toggle_status` with `open`, a private
  note, `POST /conversations/{id}/labels`, and the `Notifier`. Note the Chatwoot labels
  endpoint **replaces** the label list, so the adapter always sends the full set it wants
  the conversation to carry.

## WhatsApp direct — Meta Cloud API

| Variable | Meaning |
|---|---|
| `WHATSAPP_META_ENABLED=true` | Enables the direct WhatsApp gateway |
| `META_VERIFY_TOKEN` | Token Meta echoes in the `GET` verification |
| `META_ACCESS_TOKEN` | Graph API token used to send messages |
| `META_PHONE_NUMBER_ID` | Sending phone number id (also the `channel_account_id`) |
| `META_APP_SECRET` | Secret used to verify `X-Hub-Signature-256` |
| `META_API_VERSION` | Graph API version, default `v21.0` |

Setup: in the Meta app, set the callback URL to `https://<agent-host>/webhooks/whatsapp`
and the verify token to `META_VERIFY_TOKEN`, then subscribe to the `messages` field.

- **Verification.** Meta calls `GET /webhooks/whatsapp?hub.mode=subscribe&hub.challenge=…&hub.verify_token=…`.
  `verify_challenge` answers the challenge as plain text when `hub.mode` is `subscribe`
  and the token matches (constant-time compare), and the endpoint answers `403` otherwise.
- **Inbound.** `POST` requires `X-Hub-Signature-256` = `sha256=` + HMAC-SHA256 of the raw
  body with `META_APP_SECRET`. Without an app secret **everything is dropped** (fail
  closed). Only `text`, `audio` and `image` messages are parsed; `statuses` and unknown
  types return `None`.
- **24-hour window.** A free-form `send` only reaches a customer inside the 24-hour
  customer-service window. Outside it Meta requires a pre-approved template; the gateway
  exposes `send_template(ref, template_name, params, language=...)` for that. It is a
  gateway method, not a registered tool, so a deployment that needs out-of-window
  messaging calls it from its own follow-up path.
- Media messages carry a media id, not a URL: the attachment `url` is built as
  `{base}/{version}/{media_id}` and needs `META_ACCESS_TOKEN` to be fetched.

## SMS — Twilio

| Variable | Meaning |
|---|---|
| `SMS_TWILIO_ENABLED=true` | Enables the SMS gateway |
| `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN` | API credentials (the auth token is also the signing key) |
| `TWILIO_PHONE_NUMBER` | Sender number |
| `TWILIO_WEBHOOK_URL` | **Public** URL Twilio calls, e.g. `https://agent.example.com/webhooks/sms` |

Setup: point the number's *A message comes in* webhook at `TWILIO_WEBHOOK_URL`
(`POST`), and mark status callbacks as ignored — they are filtered anyway
(`MessageStatus` present ⇒ `None`).

- **Signature.** Twilio signs every request as
  `X-Twilio-Signature` = base64(HMAC-SHA1(auth_token, url + sorted(name+value)…)).
  The adapter reconstructs exactly that string from `TWILIO_WEBHOOK_URL` and the
  form-decoded parameters, because Twilio signs the URL it called, not the one the
  process sees behind a proxy. It follows the reference validator on one point: the
  configured URL is also tried with its scheme's default port added or removed
  (`:443`/`:80`), because Twilio may call either form. Any other difference (another
  port, another path) fails closed, so `TWILIO_WEBHOOK_URL` must still match the public
  URL.
- Only the form-encoded body is verified; Twilio's `bodySHA256` JSON mode is not
  supported, so point the number's webhook at a form-encoded URL.
- Payloads are `application/x-www-form-urlencoded`; `From` becomes the `customer_id`,
  `To` (else `TWILIO_PHONE_NUMBER`) the `channel_account_id`.
- Replies are sent via `POST /2010-04-01/Accounts/{sid}/Messages.json`.

## Email — IMAP polling + SMTP

| Variable | Meaning |
|---|---|
| `EMAIL_ENABLED=true` | Enables the email gateway and the worker's poller |
| `IMAP_HOST`, `IMAP_PORT`, `IMAP_USER`, `IMAP_PASSWORD`, `IMAP_MAILBOX` | Mailbox to read |
| `IMAP_POLL_SECONDS` | Passed to `EmailPoller` as `poll_seconds`; note the current worker calls `poll_once()` on every tick (about once a second) and does not read this value yet |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_STARTTLS` | How replies are sent |
| `EMAIL_FROM` | From address and the `channel_account_id` |

- The poller runs `SEARCH UNSEEN`, marks each fetched message `\Seen`, parses it and
  enqueues it; blocking IMAP/SMTP calls run in `asyncio.to_thread`.
- Not a customer: `Auto-Submitted` (anything but `no`), `X-Autoreply`/`X-Autorespond`,
  bulk `Precedence`, `List-Id`/`List-Unsubscribe`, `multipart/report`,
  `X-Failed-Recipients`, `mailer-daemon`/`postmaster` senders, and out-of-office
  subjects.
- Threading: the thread root (first `References` entry, else `In-Reply-To`, else the
  message id) becomes `inbox_conversation_id`, so a long email thread is one
  conversation and replies carry `In-Reply-To`/`References` plus a `Re:` subject.
- Attachments are kept as base64 `data` (the poller already holds the bytes).

## Library references

Behaviour of the external APIs above was checked against provider documentation through
Context7: `/websites/developers_chatwoot` (conversation `toggle_status`, labels,
agent-bot creation), `/websites/twilio` (webhook signature validation) and
`/fbsamples/whatsapp-api-examples` (webhook verification and template messages).
