"""``uvicorn agent_kit.gateway.main:app`` — the gateway process entry point.

``agent_kit.gateway.app.build_app`` binds its routes to the wired ports, so the ports
are built when this module is imported (no adapter connects at that point). The
asynchronous half of the wiring cannot run at import time: the FastAPI lifespan
awaits ``composition.build_runtime`` with those same ports, so ``create_tables()``,
the MCP tools, the checkpointer and the ``AgentService`` are ready before the first
request, and the resources are released on shutdown.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from agent_kit.agent.service import AgentService
from agent_kit.composition import (
    aclose_http_client,
    aclose_runtime,
    build_ports,
    build_runtime,
)
from agent_kit.config import Settings, get_settings
from agent_kit.gateway.app import build_app

logger = logging.getLogger(__name__)


class DeferredAgentService:
    """Admin API's handle on the service the lifespan wires at startup.

    ``build_app`` captures its ``agent_service`` argument in its route closures, so it
    cannot be filled in after the app is built. This proxy is that argument: the
    lifespan sets :attr:`service` before the first request and clears it on shutdown.
    """

    def __init__(self) -> None:
        self.service: AgentService | None = None

    async def resume_approval(self, approval_id: str) -> None:
        """Re-run an approved tool call through the wired service.

        Raises:
            RuntimeError: when called before startup or after shutdown.
        """
        if self.service is None:
            raise RuntimeError("the agent service is not ready")
        await self.service.resume_approval(approval_id)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the gateway for ``settings`` (the process settings by default)."""
    resolved = settings if settings is not None else get_settings()
    ports = build_ports(resolved)
    deferred = DeferredAgentService()
    app = build_app(resolved, ports, deferred)
    # ``build_app`` installs the lifespan that logs the wired channels; await the
    # rest of the async wiring inside it instead of replacing it.
    inner_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(inner_app: FastAPI) -> AsyncIterator[None]:
        async with inner_lifespan(inner_app):
            _, service = await build_runtime(resolved, ports=ports)
            deferred.service = service
            app.state.agent_service = service
            try:
                yield
            finally:
                deferred.service = None
                app.state.agent_service = None
                await aclose_runtime(service)
                await aclose_http_client()

    app.router.lifespan_context = lifespan
    return app


app: FastAPI = create_app()


__all__ = ["DeferredAgentService", "app", "create_app"]
