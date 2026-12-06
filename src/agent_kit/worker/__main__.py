"""``python -m agent_kit.worker`` — the queue worker process.

Wiring lives in the composition root, not here:

* ``AGENT_KIT_PORTS_FACTORY`` (default ``agent_kit.composition:build_ports``) is a
  factory called with ``Settings`` that returns a fully wired ``Ports``.
* ``AGENT_KIT_AGENT_SERVICE_FACTORY`` (default
  ``agent_kit.agent.service:build_agent_service``) is called with
  ``(settings, ports)`` and returns the agent service.

Both references use the ``package.module:attribute`` form so a deployment can swap
adapters without editing this module.
"""

from __future__ import annotations

import asyncio
import importlib
import logging
import os
from collections.abc import Callable
from typing import Any, cast

from agent_kit.config import Settings, get_settings
from agent_kit.worker.runtime import Worker

PORTS_FACTORY_ENV = "AGENT_KIT_PORTS_FACTORY"
AGENT_SERVICE_FACTORY_ENV = "AGENT_KIT_AGENT_SERVICE_FACTORY"
DEFAULT_PORTS_FACTORY = "agent_kit.composition:build_ports"
DEFAULT_AGENT_SERVICE_FACTORY = "agent_kit.agent.service:build_agent_service"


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


def main() -> int:
    """Build the wired worker from settings and run it until SIGTERM."""
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    settings: Settings = get_settings()
    build_ports = load_factory(
        os.environ.get(PORTS_FACTORY_ENV, DEFAULT_PORTS_FACTORY), PORTS_FACTORY_ENV
    )
    build_agent_service = load_factory(
        os.environ.get(AGENT_SERVICE_FACTORY_ENV, DEFAULT_AGENT_SERVICE_FACTORY),
        AGENT_SERVICE_FACTORY_ENV,
    )
    ports = build_ports(settings)
    agent_service = build_agent_service(settings, ports)
    asyncio.run(Worker(settings, ports, agent_service).run_forever())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
