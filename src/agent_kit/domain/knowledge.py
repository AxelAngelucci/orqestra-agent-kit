"""Knowledge base snippets returned by the KnowledgeBase port."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Snippet:
    """A retrieved piece of business knowledge used to ground a reply.

    ``source`` is a human-readable origin (file name, URL) and ``score`` the
    adapter-specific relevance score when the backend provides one.
    """

    text: str
    id: str | None = None
    source: str | None = None
    score: float | None = None


__all__ = ["Snippet"]
