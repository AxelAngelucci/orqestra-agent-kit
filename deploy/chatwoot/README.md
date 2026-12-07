# Chatwoot — deployed separately

This directory exists so nobody vendors Chatwoot into this repository. Chatwoot is a
full Rails application with its own database, Redis, background jobs, upgrades and
backups; it is deployed as its own project and the agent talks to it over its REST API
and its webhooks. See [ADR 0003](../../docs/adr/0003-chatwoot-deployed-separately.md).

## Deploy Chatwoot

Use the official material, not a copy here:

- Repository and the compose file it ships: <https://github.com/chatwoot/chatwoot> — the
  compose file lives in the repository's `docker` directory, next to the environment
  template you copy before starting it.
- Documentation portal: <https://www.chatwoot.com/docs> (self-hosted deployment,
  installation and upgrade guides).
- Developer/API reference: <https://developers.chatwoot.com>.

A typical single-host setup is: Postgres, Redis, `chatwoot/chatwoot:latest` (web) and
`chatwoot/chatwoot:latest` (`rails s -b 0.0.0.0` worker), a persistent volume for
uploads, and a reverse proxy with TLS. Keep Chatwoot's compose project separate from this
repository's `deploy/docker-compose.yml`.

## What the agent needs from Chatwoot

| Variable here | Where it comes from in Chatwoot |
|---|---|
| `CHATWOOT_BASE_URL` | The installation root, e.g. `https://chatwoot.example.com` |
| `CHATWOOT_ACCOUNT_ID` | The numeric id of the account that owns the inbox |
| `CHATWOOT_API_TOKEN` | Access token of the **AgentBot** (returned when the bot is created) when the bot talks; a user API token from *Profile settings* also works for the CRM adapter |
| `CHATWOOT_WEBHOOK_SECRET` | The secret configured for the webhook/agent bot, used to verify `X-Chatwoot-Signature` |
| `CHATWOOT_ENABLED=true` | Turns on the WhatsApp channel through Chatwoot |
| `INBOX_ADAPTER=chatwoot` | Turns on the inbox port (handoff, private notes, labels, human notification) |

## AgentBot configuration

1. **Inbox** — connect the WhatsApp channel to Chatwoot (Cloud API credentials inside
   Chatwoot, not here). Note the inbox id; conversations arriving through it are the ones
   the bot answers.
2. **AgentBot** — create it in *Account settings → Bots* (or
   `POST /api/v1/accounts/{account_id}/agent_bots`), type **webhook**, with:
   - `outgoing_url` = `https://<agent-host>/webhooks/whatsapp`
   - a name the team recognises (`Agent Kit`)
   - the returned `access_token` → `CHATWOOT_API_TOKEN`
3. **Attach the bot to the inbox** — assign the agent bot to the WhatsApp inbox, otherwise
   it receives nothing.
4. **Signature secret** — configure the webhook secret in Chatwoot and put the same value
   in `CHATWOOT_WEBHOOK_SECRET`. Deliveries are signed with
   `X-Chatwoot-Signature: sha256=<hex>` = HMAC-SHA256 over `"{timestamp}.{body}"`, and
   both headers are required: `X-Chatwoot-Timestamp` must be epoch seconds no more than
   300 s from the agent's clock, so a captured delivery cannot be replayed. An empty
   secret never verifies, so a misconfiguration drops payloads instead of accepting
   forged ones.
5. **Reachability** — if both stacks run on one host, put them on a shared Docker network
   and use the agent's internal name in `outgoing_url`; otherwise expose the agent over
   HTTPS. The endpoint must be reachable from Chatwoot's own containers.

## `pending` / `open` behaviour

The agent relies on Chatwoot's conversation status as the source of truth for "who
answers".

| Chatwoot status | Meaning for the agent |
|---|---|
| `pending` | The bot owns the conversation; inbound customer messages are parsed and answered |
| `open` | A human took over; inbound messages are ignored by the bot and the worker skips and acks the batch, auditing `{"skipped": "human_in_control"}` |
| `resolved`, `snoozed` | Also treated as human-owned: no bot answer |

- **Handoff (bot → human)** — the `persona` node calls `POST
  /api/v1/accounts/{account_id}/conversations/{id}/toggle_status` with `{"status": "open"}`,
  writes a private note with the handoff summary (`who`, `wants`, stage/score, suggested
  next step, conversation link, `@admins` mention), adds the `handoff` labels and notifies
  the team.
- **Back to the bot (human → bot)** — a human sets the conversation back to `pending`;
  status changes are mirrored into the agent's conversation store, and the next customer
  message is answered by the agent again.
- **Approvals** — a tool call that needs a human approval also hands off (`open`) and
  leaves the customer with one of the business `handoff_phrases` (or `handoff_message` when the
  list is empty); the decision is taken through
  the agent's admin API (`POST /admin/approvals/{id}/decide`), not in Chatwoot.

## API notes

- The client sends the token both as `api_access_token: <token>` and
  `Authorization: Bearer <token>`; Chatwoot v4.19.0+ documents the bearer header, older
  installations accept the first.
- `POST /conversations/{id}/labels` **overwrites** the conversation's label list, so the
  agent always sends the full set it wants the conversation to carry.
- Reply messages are posted as `outgoing` messages, optionally `private: true` for notes,
  so the customer never sees internal notes.
