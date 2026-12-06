"""Scheduler adapters.

The Postgres scheduler lives in ``agent_kit.adapters.store.postgres`` because it
shares that module's ``async_engine``; this package exports the credential-free
in-memory implementation used by the default deployment.
"""

from __future__ import annotations

from agent_kit.adapters.scheduler.memory import MemoryScheduler

__all__ = ["MemoryScheduler"]
