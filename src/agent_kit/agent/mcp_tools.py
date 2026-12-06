"""External MCP servers declared in ``Settings.mcp_servers`` (S9).

Each configured server is connected through ``MultiServerMCPClient``. Its tools join
the same registry as the native ones, named ``<server>__<tool>``, so the PRE/POST
hooks and ``config/permissions.yaml`` match them by name and nothing else in the
agent needs to know where a tool came from.

``${VAR}`` references in ``headers`` and ``env`` values are expanded from the process
environment; an unset variable is an error, so a credential is never sent as the
literal ``${VAR}``.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Protocol, cast

from langchain_core.tools import BaseTool

from agent_kit.config import Settings

if TYPE_CHECKING:
    from langchain_mcp_adapters.client import MultiServerMCPClient

_ENV_REFERENCE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_STDIO = "stdio"
_HTTP = "http"
_TRANSPORTS = frozenset({_STDIO, _HTTP, "streamable_http", "streamable-http", "sse"})


class MCPClient(Protocol):
    """The part of ``MultiServerMCPClient`` this module depends on."""

    async def get_tools(self, *, server_name: str | None = None) -> list[BaseTool]: ...


async def load_mcp_tools(settings: Settings, *, client: MCPClient | None = None) -> list[BaseTool]:
    """Load every tool exposed by the configured MCP servers.

    Args:
        settings: deployment settings carrying ``mcp_servers``.
        client: pre-built client, injected by tests and by long-lived runtimes.

    Returns:
        Every tool the servers expose; an empty list when none is configured.
    """
    if client is None and not settings.mcp_servers:
        return []
    mcp_client = client or create_mcp_client(settings)
    return list(await mcp_client.get_tools())


def _expand(values: Mapping[str, Any], server: str) -> dict[str, Any]:
    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        value = os.environ.get(name)
        if value is None:
            raise ValueError(
                f"MCP server {server}: environment variable {name} referenced in the "
                "configuration is not set"
            )
        return value

    return {key: _ENV_REFERENCE.sub(replace, str(value)) for key, value in values.items()}


def _connection(entry: Mapping[str, Any]) -> dict[str, Any]:
    name = entry.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("each MCP server needs a name")

    transport = entry.get("transport") or (_STDIO if entry.get("command") else _HTTP)
    if transport not in _TRANSPORTS:
        raise ValueError(f"unsupported MCP transport for {name}: {transport}")

    connection = {key: value for key, value in entry.items() if key != "name"}
    connection["transport"] = transport

    if transport == _STDIO:
        if not connection.get("command"):
            raise ValueError(f"MCP server {name} needs a command for the stdio transport")
        connection.setdefault("args", [])
        if connection.get("env"):
            connection["env"] = _expand(connection["env"], name)
    else:
        if not connection.get("url"):
            raise ValueError(f"MCP server {name} needs a url for the {transport} transport")
        if connection.get("headers"):
            connection["headers"] = _expand(connection["headers"], name)
    return connection


def build_connections(settings: Settings) -> dict[str, dict[str, Any]]:
    """Normalise ``settings.mcp_servers`` into ``MultiServerMCPClient`` connections.

    Raises:
        ValueError: when a server has no name, repeats a name, uses an unsupported
            transport, misses its ``command``/``url``, or references an unset
            environment variable.
    """
    connections: dict[str, dict[str, Any]] = {}
    for entry in settings.mcp_servers:
        name = entry.get("name")
        if isinstance(name, str) and name.strip() and name in connections:
            raise ValueError(f"duplicate MCP server: {name}")
        connection = _connection(entry)
        connections[str(name)] = connection
    return connections


def create_mcp_client(settings: Settings) -> MultiServerMCPClient:
    """Build the ``MultiServerMCPClient`` for the configured servers."""
    from langchain_mcp_adapters.client import MultiServerMCPClient

    connections = cast("dict[str, Any]", build_connections(settings))
    return MultiServerMCPClient(connections, tool_name_prefix=False)


def registered_name(server: str, tool: BaseTool) -> str:
    """The registry name of an MCP tool: ``<server>__<tool>``."""
    return f"{server}__{tool.name}"


__all__ = [
    "MCPClient",
    "build_connections",
    "create_mcp_client",
    "load_mcp_tools",
    "registered_name",
]
