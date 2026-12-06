# ADR 0003 — Chatwoot is deployed separately

## Context

S2 is explicit: "chatwoot va a parte pero el agente debe soportar ese u otros crmas,
erps, etc". Chatwoot is a full Rails application (Postgres, Redis, Sidekiq, its own
web UI, its own upgrade path and its own backup story). Vendoring it into this
repository would mean owning its releases, its migrations and its security advisories,
and would make the boilerplate heavier than the agent it contains.

## Decision

Keep Chatwoot out of this repository and out of `deploy/docker-compose.yml`.

- `deploy/docker-compose.yml` ships `api`, `worker`, `postgres` and `redis` only.
- The agent reaches Chatwoot only through configuration:
  `CHATWOOT_BASE_URL`, `CHATWOOT_ACCOUNT_ID`, `CHATWOOT_API_TOKEN`,
  `CHATWOOT_WEBHOOK_SECRET`, `CHATWOOT_HMAC_TOKEN`, `CHATWOOT_ENABLED`, and
  `INBOX_ADAPTER=chatwoot` when the inbox is used.
- `deploy/chatwoot/README.md` points at the official compose file and documentation and
  documents the AgentBot configuration (outgoing URL → `/webhooks/whatsapp`, secret,
  `pending`/`open` behaviour). No Chatwoot source, image tag or compose file is copied
  here.
- Two adapters talk to it: `adapters/inbox/chatwoot/` (the `Inbox` port: status cycle,
  private notes, labels, handoff notification) and `adapters/crm/chatwoot/` (the `CRM`
  port: contacts, stage, next step, notes).

## Consequences

- A deployment can run without Chatwoot at all: `INBOX_ADAPTER=none`, and handoff still
  works — it sets the conversation status to `OPEN` in the `ConversationStore`, records
  the `handoff` event and calls the `Notifier`.
- The webhook between the two systems is public-facing, so its signature is verified
  (`adapters/inbox/chatwoot/webhook.py`, HMAC-SHA256 over `"{timestamp}.{body}"` with
  `X-Chatwoot-Signature` plus a required, freshness-checked `X-Chatwoot-Timestamp`) and an
  empty secret never passes.
- Upgrading Chatwoot is an operational task of the Chatwoot deployment; this repository
  only pins the API surface it uses (conversation messages, `toggle_status`, labels,
  contacts, notes).
- Two Docker Compose projects must share a network (or a public URL) for Chatwoot to
  reach the agent's `/webhooks/whatsapp`; that link is documented, not automated.
