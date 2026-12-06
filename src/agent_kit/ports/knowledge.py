"""KnowledgeBase port: retrieval used to ground replies."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from agent_kit.domain.knowledge import Snippet


@runtime_checkable
class KnowledgeBase(Protocol):
    """Document store queried for business knowledge (FAQs, policies, manuals)."""

    async def search(self, query: str, k: int = 4) -> list[Snippet]:
        """Return at most ``k`` snippets relevant to ``query``, best first."""
        ...


__all__ = ["KnowledgeBase"]
