"""Inbound: an optional model review when the keyword rules are inconclusive.

A keyword list catches what it was written for; it misses sarcasm, implicit aggression
and a manipulation phrased in new words. When ``model_review_enabled`` is true and the
reply composer exposes a reviewer, this guardrail asks the same model one structured
yes/no question and hands the conversation over when the answer is yes.

It costs one model call per message that reached this point (the keyword rules already
stopped the obvious ones), so it ships disabled: ``model_review_enabled: false``. On an
error or a timeout it falls back to the keyword verdict, which is ``permit`` here.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

from agent_kit.guardrails.base import GuardrailDecision, handoff, permit
from agent_kit.guardrails.context import GuardrailContext

#: Name of the guardrail, also the ``guardrail`` key of its audit events.
MODEL_REVIEW = "model_review"

#: Reason recorded when the model flags the message.
MODEL_REVIEW_FLAGGED = "model_review_flagged"

#: Reason recorded when the model clears the message.
MODEL_REVIEW_CLEAR = "model_review_clear"

#: Reason recorded when the model could not answer (the keyword verdict stands).
MODEL_REVIEW_UNAVAILABLE = "model_review_unavailable"

#: A reviewer answers ``True`` when the message needs a person, ``None`` when unsure.
Reviewer = Callable[[str], Awaitable[bool | None]]


class ModelReview:
    """Inbound: ask the model only about the messages the keyword lists let through."""

    name = MODEL_REVIEW

    def __init__(self, reviewer: Reviewer | None, *, timeout_seconds: float = 30.0) -> None:
        self._reviewer = reviewer
        self._timeout = timeout_seconds

    async def evaluate(self, context: GuardrailContext) -> GuardrailDecision:
        """Hand off on a positive verdict; keep the keyword verdict otherwise."""
        if self._reviewer is None:
            return permit(self.name, reason="model_review_disabled")
        text = context.inbound_text()
        if not text.strip():
            return permit(self.name, reason=MODEL_REVIEW_CLEAR)
        try:
            verdict = await asyncio.wait_for(self._reviewer(text), timeout=self._timeout)
        except TimeoutError:
            return permit(self.name, reason=MODEL_REVIEW_UNAVAILABLE)
        except Exception:
            return permit(self.name, reason=MODEL_REVIEW_UNAVAILABLE)
        if verdict is True:
            return handoff(self.name, MODEL_REVIEW_FLAGGED, severity="warning")
        return permit(self.name, reason=MODEL_REVIEW_CLEAR)


__all__ = [
    "MODEL_REVIEW",
    "MODEL_REVIEW_CLEAR",
    "MODEL_REVIEW_FLAGGED",
    "MODEL_REVIEW_UNAVAILABLE",
    "ModelReview",
    "Reviewer",
]
