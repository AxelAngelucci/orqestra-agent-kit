"""Queue adapters: inbound message batching for the worker.

``MemoryQueue`` is the single-process default; ``RedisQueue`` is the shared queue for
deployments with several worker processes.
"""

from __future__ import annotations

from agent_kit.adapters.queue.memory import MemoryQueue
from agent_kit.adapters.queue.redis import RedisQueue

__all__ = ["MemoryQueue", "RedisQueue"]
