"""Inbound: a phone or email the business blocked never gets an answer.

``blocked_contacts`` lists customers the agent must ignore (a supplier, someone who
abused the number, an internal test). The match is normalised — phones compare by
their digits, emails by their lowercase text — so ``+54 9 11 5555-0000`` and
``5491155550000`` are the same contact.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from agent_kit.guardrails.base import GuardrailDecision, block, permit
from agent_kit.guardrails.context import GuardrailContext

#: Name of the guardrail, also the ``guardrail`` key of its audit events.
BLOCKED_CONTACTS = "blocked_contacts"

#: Reason recorded when a blocked contact writes in.
BLOCKED_CONTACT = "blocked_contact"

_DIGITS = re.compile(r"[^0-9]")


def normalize_contact(value: str) -> str:
    """Normalise a phone or an email so both spellings of one contact compare equal."""
    text = value.strip().casefold()
    if "@" in text:
        return text
    return _DIGITS.sub("", text)


class BlockedContacts:
    """Inbound: nothing is sent back to a blocked customer, not even a handoff phrase."""

    name = BLOCKED_CONTACTS

    def __init__(self, blocked: Sequence[str] = ()) -> None:
        self._blocked = frozenset(
            normalized for normalized in map(normalize_contact, blocked) if normalized
        )

    @property
    def blocked(self) -> frozenset[str]:
        """The normalised block list, for the docs and the setup skill."""
        return self._blocked

    async def evaluate(self, context: GuardrailContext) -> GuardrailDecision:
        """Block the turn when any identifier of the customer is on the list."""
        for candidate in context.customer_ids():
            if normalize_contact(candidate) in self._blocked:
                return block(self.name, BLOCKED_CONTACT, severity="warning")
        return permit(self.name, reason="contact_allowed")


__all__ = [
    "BLOCKED_CONTACT",
    "BLOCKED_CONTACTS",
    "BlockedContacts",
    "normalize_contact",
]
