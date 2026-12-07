"""The "no ERP" adapter: a deployment that has no stock, price or balance system.

Plenty of businesses run the agent before they have anything to connect: stock lives in
someone's head, prices in a PDF, balances in an accountant's file. Choosing
``ERP_ADAPTER=none`` is honest about that instead of answering with the demo catalogue:

* every port method raises, so a tool call can never return invented data;
* the tools registry leaves the six ``erp_*`` tools out (``agent_kit.agent.tools``), so
  the model is not even offered them;
* ``prompts/decidir.md`` tells the model to hand the conversation to a person with a
  summary when the ERP tools are missing.

The port raises ``LookupError`` — the error the other adapters use for "this system does
not know that id" — and the registry turns it into a ``ToolError`` naming the problem.
"""

from __future__ import annotations

from agent_kit.domain.erp import Money, Order, OrderStatus, ProductPrice, Quote, StockLevel
from agent_kit.domain.tools import QuoteDraft

#: Message every method raises: the business has no ERP connected.
NOT_CONFIGURED = "ERP no configurado"


class NoERP:
    """``ERP`` port for a deployment that deliberately has no ERP."""

    async def stock(self, product: str) -> StockLevel:
        raise self._refuse("stock", product)

    async def price(self, product: str) -> ProductPrice:
        raise self._refuse("price", product)

    async def order_status(self, order_id: str) -> OrderStatus:
        raise self._refuse("order_status", order_id)

    async def balance(self, customer_id: str) -> Money:
        raise self._refuse("balance", customer_id)

    async def create_quote(self, draft: QuoteDraft) -> Quote:
        raise self._refuse("create_quote", draft.product)

    async def create_order(self, draft: QuoteDraft) -> Order:
        raise self._refuse("create_order", draft.product)

    @staticmethod
    def _refuse(operation: str, subject: str) -> LookupError:
        """The error of an operation the deployment cannot answer."""
        return LookupError(
            f"{NOT_CONFIGURED}: {operation} for {subject!r} is not available; "
            "pass the request to a person from the team"
        )


__all__ = ["NOT_CONFIGURED", "NoERP"]
