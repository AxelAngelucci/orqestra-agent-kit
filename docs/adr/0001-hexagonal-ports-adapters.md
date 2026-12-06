# ADR 0001 — Hexagonal ports and adapters

## Context

The boilerplate has to be deployable "in any company" (S1) while Chatwoot is only one
possible CRM/ERP/inbox (S2). Every business already has its own systems, and a demo
must run with no credentials at all. Coupling the agent to one vendor's SDK would make
both requirements impossible: a deployment would need code changes to swap HubSpot for
Chatwoot contacts, or the demo ERP for a real one.

## Decision

Structure the code as ports and adapters.

- `src/agent_kit/domain/` holds pure entities and enums; no I/O, no vendor types.
- `src/agent_kit/ports/` declares every capability as a `typing.Protocol`
  (`ChannelGateway`, `Inbox`, `CRM`, `ERP`, `Calendar`, `KnowledgeBase`,
  `ConversationStore`, `Queue`, `AuditLog`, `ApprovalStore`, `Scheduler`, `Notifier`),
  all `runtime_checkable` so `isinstance(adapter, Port)` works in tests.
- `src/agent_kit/adapters/<port>/<name>/` implements them; an adapter may import only
  `agent_kit.domain`, `agent_kit.ports` and `agent_kit.config`.
- `Ports` (`ports/__init__.py`) groups one wired set, so the gateway, the worker and
  `AgentService` receive everything through a single object. `Ports.inbox` is
  `Inbox | None` because a human inbox is optional per deployment.
- `Settings` (pydantic-settings) selects the adapter per port with one variable
  (`CRM_ADAPTER=memory|chatwoot|hubspot`, …) and fails at startup when the selected
  adapter lacks credentials.
- The composition root (`composition.py`) is the only module that maps ports to
  adapters: `build_ports(settings)`, `prepare_ports(ports)`,
  `build_runtime(settings) -> (Ports, AgentService)`.

## Consequences

- Every port ships an in-memory implementation, which is what makes the zero-credential
  default and the test suite possible; the same suite (`tests/contract/suite.py`) runs
  against the real adapters.
- Adding a vendor means one new adapter package plus an enum value; no change in the
  agent core, the gateway or the worker.
- The agent core cannot use vendor-specific features directly; anything a vendor
  exposes must be expressible in the port (for example Chatwoot's `notify_human` is
  part of `Inbox`, not of `AgentService`).
- Some duplication is expected — Chatwoot appears twice (`adapters/inbox/chatwoot` for
  the inbox, `adapters/crm/chatwoot` for contacts). They are separate adapters that
  share a REST client through structural typing, so neither imports the other.
