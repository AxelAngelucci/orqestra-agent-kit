# ADR 0004 — External MCP tools run behind the same hooks

## Context

S9 ("tambien deberiamos poder conectarle mcps") asks for external MCP servers. The
naive integration — hand the MCP tools straight to the model — would create a second,
ungoverned tool path: MCP tools would skip `config/permissions.yaml`, skip the PRE/POST
hooks, and never appear in the audit trail. That contradicts S6 (permissions, hooks and
logs are part of the agent).

## Decision

Register MCP tools in the same `ToolRegistry` as native tools, under the name
`<server>__<tool>`.

- `agent/mcp_tools.py` normalises `Settings.mcp_servers` (a JSON list of
  `{name, transport, command?, args?, env?, url?, headers?}`) into
  `MultiServerMCPClient` connections. `stdio` and the HTTP transports are supported;
  `"http"`, `"streamable_http"`, `"streamable-http"` and `"sse"` are accepted as
  declared. `${VAR}` references inside `headers`/`env` are expanded from the process
  environment, and an unset variable is an error so a credential is never sent as the
  literal `${VAR}`.
- `ToolRegistry.register_langchain_tools(server, tools)` wraps each MCP tool as a
  `ToolSpec` with `source="mcp"`, `args_schema=None` (the server validates its own
  arguments) and a runner that calls `tool.ainvoke` and normalises the return value. The
  registry prefixes the name itself, and the client is created with
  `MultiServerMCPClient(connections, tool_name_prefix=False)` so the prefix is applied
  exactly once.
- Because the registry name is the only thing the policy sees, `auto: [docs__*]`,
  an `approval_required` threshold or a `blocked` pattern work for MCP tools exactly as
  for native ones. `AgentService.register_mcp_tools` is the entry point the composition
  root uses.
- `MCP_SERVERS=[]` is the default: no server, no connection, no cost.

## Consequences

- One governance path: every tool call — native or MCP — goes through `Hooks.run_pre`
  (schema validation + permission policy) and `Hooks.run_post` (audit + error
  detection), so `tool_call` events are comparable.
- The permission policy has to name MCP tools explicitly (deny by default). A newly
  connected server is inert until its tools are allowed in `config/permissions.yaml`;
  that is deliberate.
- MCP argument validation belongs to the server, so the PRE hook can only validate the
  tool name and the policy thresholds for MCP tools, not the argument schema.
- A broken MCP server fails at load time (bad transport, missing `command`/`url`,
  unset `${VAR}`, duplicate server name), not silently at first call.
