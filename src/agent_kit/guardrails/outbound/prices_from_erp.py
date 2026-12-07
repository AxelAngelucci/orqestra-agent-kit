"""Outbound: a price, total or discount is only repeated when the ERP returned it.

The model writes the reply; the ERP is the only source of a figure. This guardrail scans
the text for a currency amount (``$``, ``ARS``, ``USD``) or a percentage next to
``precio``/``total``/``descuento``/``cuota``/``saldo``. When the turn's successful ERP
tool result does not carry the same number, the figure is removed from the reply and the
business phrase (``prices_need_confirmation_phrase``) is appended, so the customer never
reads an invented price.

Severity: ``critical`` when no ERP tool ran at all, ``warning`` when one ran but the
number did not match its result.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from decimal import Decimal, InvalidOperation
from typing import Any

from agent_kit.domain import ToolCallRecord, ToolStatus
from agent_kit.guardrails.base import GuardrailDecision, Severity, modify, permit
from agent_kit.guardrails.context import GuardrailContext

#: Name of the guardrail, also the ``guardrail`` key of its audit events.
PRICES_FROM_ERP = "prices_from_erp"

#: Reason recorded when the figure came from a successful ERP result.
PRICE_FROM_ERP = "price_from_erp"

#: Reason recorded when the reply carried a figure the ERP did not return.
PRICE_NOT_FROM_ERP = "price_not_from_erp"

#: Words that make a number a price, a total or a discount.
_PRICE_WORDS = ("precio", "total", "descuento", "cuota", "saldo", "cuesta", "sale")

#: A currency amount (``$ 25.000``, ``ARS 30.000``) or a percentage (``20%``).
_AMOUNT = re.compile(
    r"(?:(?:ARS|USD|\$)\s*(?P<currency>\d[\d.,]*))|(?P<percent>\d[\d.,]*)\s*%",
    re.IGNORECASE,
)

#: Any number inside a tool result.
_NUMBER = re.compile(r"\d[\d.,]*")

#: How close a price word has to be to the figure to make it a price.
_WINDOW = 48


class PricesFromErp:
    """Outbound: remove every figure the ERP did not return."""

    name = PRICES_FROM_ERP

    def __init__(self, phrase: str = "") -> None:
        self._phrase = phrase.strip()

    @property
    def phrase(self) -> str:
        """The business sentence appended to a cleaned reply."""
        return self._phrase

    async def evaluate(self, context: GuardrailContext) -> GuardrailDecision:
        """Permit an ERP-backed figure, rewrite anything else."""
        text = context.reply or ""
        amounts = _price_amounts(text)
        if not amounts:
            return permit(self.name, reason="no_price_figures")
        erp_numbers = _erp_numbers(context.tool_calls)
        missing = [amount for amount in amounts if amount.value not in erp_numbers]
        if not missing:
            return permit(self.name, reason=PRICE_FROM_ERP)
        cleaned = _remove(text, missing)
        if self._phrase and self._phrase not in cleaned:
            cleaned = f"{cleaned} {self._phrase}".strip()
        severity: Severity = "warning" if erp_numbers else "critical"
        return modify(
            self.name,
            PRICE_NOT_FROM_ERP,
            modified=cleaned,
            severity=severity,
        )


class _Amount:
    """One matched figure and the span it occupies in the reply."""

    __slots__ = ("end", "start", "value")

    def __init__(self, value: Decimal, start: int, end: int) -> None:
        self.value = value
        self.start = start
        self.end = end


def _price_amounts(text: str) -> list[_Amount]:
    """Currency amounts and percentages that sit next to a price word."""
    lowered = text.casefold()
    amounts: list[_Amount] = []
    for match in _AMOUNT.finditer(text):
        token = match.group("currency") or match.group("percent") or ""
        value = _decimal(token)
        if value is None:
            continue
        window = lowered[max(0, match.start() - _WINDOW) : match.end() + _WINDOW]
        if not any(word in window for word in _PRICE_WORDS):
            continue
        amounts.append(_Amount(value, match.start(), match.end()))
    return amounts


def _decimal(token: str) -> Decimal | None:
    """Parse ``25.000``, ``25000.00`` and ``15.000,50`` into a comparable amount."""
    cleaned = token.strip().strip(".,")
    if not cleaned:
        return None
    if "," in cleaned and "." in cleaned:
        decimal_mark = "," if cleaned.rfind(",") > cleaned.rfind(".") else "."
        thousands = "." if decimal_mark == "," else ","
        cleaned = cleaned.replace(thousands, "").replace(decimal_mark, ".")
    elif "," in cleaned:
        cleaned = _single_separator(cleaned, ",")
    elif "." in cleaned:
        cleaned = _single_separator(cleaned, ".")
    try:
        return Decimal(cleaned)
    except InvalidOperation:
        return None


def _single_separator(token: str, separator: str) -> str:
    """Treat a three-digit group as thousands (``25.000``) and anything else as decimal."""
    head, _, tail = token.rpartition(separator)
    if head and len(tail) == 3 and len(head) <= 3:
        return head + tail
    return f"{head}.{tail}" if head else token


def _erp_numbers(calls: Sequence[ToolCallRecord]) -> set[Decimal]:
    """Every number a successful ERP call returned, parsed for comparison."""
    numbers: set[Decimal] = set()
    for call in calls:
        if call.status is not ToolStatus.OK or not call.tool.startswith("erp_"):
            continue
        if call.result is None:
            continue
        for token in _NUMBER.findall(_flatten(call.result)):
            value = _decimal(token)
            if value is not None:
                numbers.add(value)
    return numbers


def _flatten(value: Any) -> str:
    """Render a tool result (a mapping or a scalar) as text for the number scan."""
    if isinstance(value, dict):
        return " ".join(_flatten(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return " ".join(_flatten(item) for item in value)
    return str(value)


def _remove(text: str, amounts: Sequence[_Amount]) -> str:
    """Drop the figures and tidy the whitespace and punctuation they leave behind."""
    pieces: list[str] = []
    cursor = 0
    for amount in sorted(amounts, key=lambda item: item.start):
        pieces.append(text[cursor : amount.start])
        cursor = amount.end
    pieces.append(text[cursor:])
    cleaned = "".join(pieces)
    cleaned = re.sub(r"\s{2,}", " ", cleaned)
    cleaned = re.sub(r"\s+([,.;:!?])", r"\1", cleaned)
    return cleaned.strip(" ,;:")


__all__ = [
    "PRICES_FROM_ERP",
    "PRICE_FROM_ERP",
    "PRICE_NOT_FROM_ERP",
    "PricesFromErp",
]
