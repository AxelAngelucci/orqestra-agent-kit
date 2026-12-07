"""Outbound: a reply longer than the channel accepts is truncated, never dropped.

``max_reply_chars`` defaults to 4096, the WhatsApp text message limit. A longer reply
is cut at the last sentence boundary that fits, so the customer reads complete
sentences, and the decision is audited as a ``warning``: the model wrote too much and
the business should see it.
"""

from __future__ import annotations

from agent_kit.guardrails.base import GuardrailDecision, modify, permit
from agent_kit.guardrails.context import GuardrailContext

#: Name of the guardrail, also the ``guardrail`` key of its audit events.
LENGTH = "reply_length"

#: Reason recorded when the reply had to be cut.
REPLY_TOO_LONG = "reply_too_long"

#: Where a sentence ends, from the strongest boundary to the weakest.
_BOUNDARIES = (". ", "! ", "? ", ".\n", "!\n", "?\n", "\n", "; ", ", ")


class ReplyLength:
    """Outbound: cap the reply at the channel limit, cutting at a sentence boundary."""

    name = LENGTH

    def __init__(self, max_chars: int = 4096) -> None:
        self._max_chars = max_chars

    @property
    def max_chars(self) -> int:
        """The configured cap."""
        return self._max_chars

    async def evaluate(self, context: GuardrailContext) -> GuardrailDecision:
        """Truncate a reply that exceeds the cap, leaving shorter ones untouched."""
        text = context.reply or ""
        if len(text) <= self._max_chars:
            return permit(self.name, reason="within_limit")
        return modify(
            self.name,
            REPLY_TOO_LONG,
            modified=truncate(text, self._max_chars),
            severity="warning",
        )


def truncate(text: str, limit: int) -> str:
    """Cut ``text`` to ``limit`` characters at the last sentence boundary that fits.

    The latest boundary wins, whatever its kind, so the cut keeps as much of the reply as
    possible. A closing mark (``.``, ``!``, ``?``) stays with the sentence; any other
    separator is dropped, so the text never ends with a dangling space or comma.
    """
    window = text[:limit]
    cut = 0
    for boundary in _BOUNDARIES:
        index = window.rfind(boundary)
        if index <= 0:
            continue
        end = index + 1 if boundary[0] in ".!?" else index
        if end > cut and window[:end].strip():
            cut = end
    return window[:cut].rstrip() if cut else window.rstrip()


__all__ = ["LENGTH", "REPLY_TOO_LONG", "ReplyLength", "truncate"]
