"""``python -m agent_kit.worker`` — the queue worker process.

Wiring lives in the composition root, not here. Two overrides let a deployment swap
the wiring without editing this module:

* ``AGENT_KIT_AGENT_SERVICE_FACTORY`` (default
  ``agent_kit.composition:build_runtime``) is the runtime factory. It is called with
  ``Settings`` and returns ``(ports, agent_service)``; it may be a coroutine
  function, which is how the default waits for ``create_tables()`` and the MCP tools.
* ``AGENT_KIT_PORTS_FACTORY`` (default ``agent_kit.composition:build_ports``) wires
  the ports for the older shape: a factory called with ``(settings, ports)`` that
  returns only the agent service. Both shapes keep working, so a deployment that
  replaced just the service factory is unaffected.

Both references use the ``package.module:attribute`` form.
"""

from __future__ import annotations

import asyncio
import importlib
import inspect
import logging
import os
from collections.abc import Callable
from typing import Any, cast

from agent_kit.config import Settings, get_settings
from agent_kit.worker.runtime import Worker

PORTS_FACTORY_ENV = "AGENT_KIT_PORTS_FACTORY"
AGENT_SERVICE_FACTORY_ENV = "AGENT_KIT_AGENT_SERVICE_FACTORY"
DEFAULT_PORTS_FACTORY = "agent_kit.composition:build_ports"
DEFAULT_AGENT_SERVICE_FACTORY = "agent_kit.composition:build_runtime"


def load_factory(reference: str, env_var: str | None = None) -> Callable[..., Any]:
    """Import the ``package.module:attribute`` callable named by ``reference``.

    Raises:
        RuntimeError: when the reference is malformed, the module cannot be imported
            or the attribute is not callable. The message names ``env_var`` so a
            misconfigured deployment is easy to fix.
    """
    origin = env_var or "the worker configuration"
    module_name, _, attribute = reference.partition(":")
    if not module_name or not attribute:
        raise RuntimeError(f"{origin} must look like 'package.module:attribute', got {reference!r}")
    try:
        module = importlib.import_module(module_name)
    except ImportError as exc:
        raise RuntimeError(
            f"{origin} points at {module_name!r}, which cannot be imported: {exc}"
        ) from exc
    factory = getattr(module, attribute, None)
    if not callable(factory):
        raise RuntimeError(f"{origin} points at {reference!r}, which is not a callable factory")
    return cast("Callable[..., Any]", factory)


def accepts_ports(factory: Callable[..., Any]) -> bool:
    """Whether ``factory`` is the ``(settings, ports) -> AgentService`` shape.

    A runtime factory (``build_runtime``) takes the settings only and returns both
    objects; the legacy service factory needs the ports, so it takes two positional
    arguments.
    """
    try:
        parameters = inspect.signature(factory).parameters.values()
    except (TypeError, ValueError):  # builtins and C callables expose no signature
        return False
    positional = [
        parameter
        for parameter in parameters
        if parameter.kind
        in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    return len(positional) >= 2


async def resolve_runtime(
    settings: Settings,
    ports_factory: Callable[..., Any],
    service_factory: Callable[..., Any],
) -> tuple[Any, Any]:
    """Build the ports and the agent service, accepting both factory shapes.

    Raises:
        RuntimeError: when a settings-only factory does not return
            ``(ports, agent_service)``.
    """
    if accepts_ports(service_factory):
        ports = ports_factory(settings)
        if inspect.isawaitable(ports):
            ports = await ports
        service = service_factory(settings, ports)
        if inspect.isawaitable(service):
            service = await service
        return ports, service

    runtime = service_factory(settings)
    if inspect.isawaitable(runtime):
        runtime = await runtime
    if not (isinstance(runtime, tuple) and len(runtime) == 2):
        raise RuntimeError(
            f"{AGENT_SERVICE_FACTORY_ENV} must return (ports, agent_service) when it is "
            f"called with the settings only, got {type(runtime).__name__}"
        )
    ports, service = runtime
    return ports, service


async def run(
    settings: Settings, ports_factory: Callable[..., Any], service_factory: Callable[..., Any]
) -> None:
    """Wire the worker and consume the queue until SIGTERM."""
    ports, agent_service = await resolve_runtime(settings, ports_factory, service_factory)
    await Worker(settings, ports, agent_service).run_forever()


def main() -> int:
    """Build the wired worker from settings and run it until SIGTERM."""
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    settings: Settings = get_settings()
    ports_factory = load_factory(
        os.environ.get(PORTS_FACTORY_ENV, DEFAULT_PORTS_FACTORY), PORTS_FACTORY_ENV
    )
    service_factory = load_factory(
        os.environ.get(AGENT_SERVICE_FACTORY_ENV, DEFAULT_AGENT_SERVICE_FACTORY),
        AGENT_SERVICE_FACTORY_ENV,
    )
    asyncio.run(run(settings, ports_factory, service_factory))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
