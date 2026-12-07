"""Inbound: without an ERP, stock/price/order/balance requests go to a person.

``ERP_ADAPTER=none`` means the deployment has no stock, price, order or balance source:
:mod:`agent_kit.agent.tools` leaves the ``erp_*`` tools out, and until now the rule only
lived in ``prompts/decidir.md`` ("si el negocio no tiene ERP, no inventes datos"). This
guardrail states it as code: when the customer text asks for one of those things and
``erp_adapter`` is ``none``, the turn is a ``handoff`` with the ``erp_unavailable``
reason, so the agent does not guess and the team sees why.

With any other adapter (``memory``, ``excel``, ``sheets``, ``rest``) the rule permits:
the tools are there and the model answers from them.
"""

from __future__ import annotations

from collections.abc import Sequence

from agent_kit.config import ErpAdapter
from agent_kit.guardrails.base import GuardrailDecision, handoff, permit
from agent_kit.guardrails.content.keywords import KeywordSet
from agent_kit.guardrails.context import GuardrailContext

#: Name of the guardrail, also the ``guardrail`` key of its audit events.
ERP_AVAILABILITY = "erp_availability"

#: Reason recorded when the business has no ERP and the customer asks about it.
ERP_UNAVAILABLE = "erp_unavailable"


class ErpAvailability:
    """Inbound: no connected ERP means ERP questions are escalated, not answered."""

    name = ERP_AVAILABILITY

    def __init__(self, keywords: Sequence[str] = ()) -> None:
        self._keywords = KeywordSet(keywords)

    @property
    def keywords(self) -> tuple[str, ...]:
        """The configured keywords, as written in the YAML file."""
        return self._keywords.entries

    async def evaluate(self, context: GuardrailContext) -> GuardrailDecision:
        """Hand off an ERP request when ``erp_adapter`` is ``none``."""
        settings = context.settings
        if settings is None or settings.erp_adapter is not ErpAdapter.NONE:
            return permit(self.name, reason="erp_configured")
        if self._keywords.match(context.inbound_text()) is not None:
            return handoff(self.name, ERP_UNAVAILABLE, severity="warning")
        return permit(self.name, reason="no_erp_request")


__all__ = ["ERP_AVAILABILITY", "ERP_UNAVAILABLE", "ErpAvailability"]
