"""External MCP servers: connection config, loading tools, registry naming."""

from __future__ import annotations

from typing import Any

import pytest
from langchain_core.tools import StructuredTool
from tests.unit.agent.support import make_ports

from agent_kit.agent.mcp_tools import build_connections, create_mcp_client, load_mcp_tools
from agent_kit.agent.permissions import Allowed, Blocked, PermissionPolicy
from agent_kit.agent.tools import ToolRegistry, build_tool_registry
from agent_kit.config import Settings


def fake_langchain_tool(name: str = "search", *, answer: str = "ok") -> StructuredTool:
    async def run(**kwargs: Any) -> str:
        del kwargs
        return answer

    return StructuredTool.from_function(
        coroutine=run, name=name, description=f"{name} from an MCP server"
    )


class FakeMCPClient:
    """Stands in for ``MultiServerMCPClient`` without spawning anything."""

    def __init__(self, tools: list[Any]) -> None:
        self.tools = tools
        self.calls = 0

    async def get_tools(self, *, server_name: str | None = None) -> list[Any]:
        del server_name
        self.calls += 1
        return self.tools


def test_no_servers_means_no_connections() -> None:
    assert build_connections(Settings()) == {}


def test_stdio_server_is_normalised() -> None:
    settings = Settings(
        mcp_servers=[
            {"name": "files", "command": "npx", "args": ["-y", "server-filesystem", "."]},
        ]
    )

    connections = build_connections(settings)

    assert connections["files"]["transport"] == "stdio"
    assert connections["files"]["command"] == "npx"
    assert connections["files"]["args"] == ["-y", "server-filesystem", "."]


def test_http_server_is_normalised_and_headers_expand_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DOCS_TOKEN", "token-123")
    settings = Settings(
        mcp_servers=[
            {
                "name": "docs",
                "transport": "http",
                "url": "https://mcp.example.com/mcp",
                "headers": {"Authorization": "Bearer ${DOCS_TOKEN}"},
            }
        ]
    )

    connections = build_connections(settings)

    assert connections["docs"]["transport"] == "http"
    assert connections["docs"]["headers"] == {"Authorization": "Bearer token-123"}


def test_stdio_env_expands_env() -> None:
    settings = Settings(
        mcp_servers=[
            {
                "name": "math",
                "transport": "stdio",
                "command": "python",
                "args": ["server.py"],
                "env": {"HOME_COPY": "${HOME}"},
            }
        ]
    )

    connections = build_connections(settings)

    assert connections["math"]["env"]["HOME_COPY"].startswith(("/", "C"))


def test_missing_env_var_in_headers_fails_loudly() -> None:
    settings = Settings(
        mcp_servers=[
            {
                "name": "docs",
                "transport": "http",
                "url": "https://mcp.example.com/mcp",
                "headers": {"Authorization": "Bearer ${NOPE_NOT_SET}"},
            }
        ]
    )

    with pytest.raises(ValueError, match="NOPE_NOT_SET"):
        build_connections(settings)


def test_server_needs_a_name() -> None:
    settings = Settings(mcp_servers=[{"command": "python", "args": []}])

    with pytest.raises(ValueError, match="name"):
        build_connections(settings)


def test_duplicate_server_names_are_rejected() -> None:
    settings = Settings(
        mcp_servers=[
            {"name": "files", "command": "python", "args": []},
            {"name": "files", "command": "python", "args": []},
        ]
    )

    with pytest.raises(ValueError, match="duplicate MCP server"):
        build_connections(settings)


def test_unknown_transport_is_rejected() -> None:
    settings = Settings(mcp_servers=[{"name": "weird", "transport": "carrier-pigeon"}])

    with pytest.raises(ValueError, match="transport"):
        build_connections(settings)


def test_http_server_needs_a_url() -> None:
    settings = Settings(mcp_servers=[{"name": "docs", "transport": "http"}])

    with pytest.raises(ValueError, match="url"):
        build_connections(settings)


def test_stdio_server_needs_a_command() -> None:
    settings = Settings(mcp_servers=[{"name": "files", "transport": "stdio"}])

    with pytest.raises(ValueError, match="command"):
        build_connections(settings)


async def test_load_mcp_tools_uses_the_client() -> None:
    client = FakeMCPClient([fake_langchain_tool("search")])
    settings = Settings(mcp_servers=[{"name": "docs", "url": "https://x/mcp"}])

    tools = await load_mcp_tools(settings, client=client)

    assert [tool.name for tool in tools] == ["search"]
    assert client.calls == 1


async def test_load_mcp_tools_without_servers_is_empty() -> None:
    assert await load_mcp_tools(Settings()) == []


def test_create_mcp_client_wires_the_connections() -> None:
    settings = Settings(
        mcp_servers=[{"name": "docs", "transport": "http", "url": "https://mcp.example.com/mcp"}]
    )

    client = create_mcp_client(settings)

    assert set(client.connections) == {"docs"}


def test_mcp_tools_are_registered_as_server_double_underscore_tool() -> None:
    registry = build_tool_registry(make_ports())

    names = registry.register_langchain_tools("docs", [fake_langchain_tool("search")])

    assert names == ["docs__search"]
    assert "docs__search" in registry
    spec = registry.get("docs__search")
    assert spec is not None
    assert spec.source == "mcp"


async def test_mcp_tool_runs_through_the_registry() -> None:
    registry = ToolRegistry()

    registry.register_langchain_tools("docs", [fake_langchain_tool("search", answer="found it")])

    result = await registry.run("docs__search", {"q": "garantia"})

    assert result == {"text": "found it"}


async def test_mcp_tool_names_honour_the_permission_policy() -> None:
    policy = PermissionPolicy(auto=("docs__*",), blocked=("docs__delete",))

    assert isinstance(policy.evaluate("docs__search", {}), Allowed)
    assert isinstance(policy.evaluate("docs__delete", {}), Blocked)
    assert isinstance(policy.evaluate("other__search", {}), Blocked)
