"""ERP port: stock, prices, balances, orders and quotes."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from agent_kit.domain.erp import Money, Order, OrderStatus, ProductPrice, Quote, StockLevel
from agent_kit.domain.tools import QuoteDraft


@runtime_checkable
class ERP(Protocol):
    """Business system of record (in-memory demo or a generic REST/OpenAPI ERP).

    Implementations raise ``LookupError`` for unknown products, orders or customers.
    """

    async def stock(self, product: str) -> StockLevel:
        """Current stock level of ``product``."""
        ...

    async def price(self, product: str) -> ProductPrice:
        """Current list price of ``product``."""
        ...

    async def order_status(self, order_id: str) -> OrderStatus:
        """Status of an existing order."""
        ...

    async def balance(self, customer_id: str) -> Money:
        """Outstanding balance of a customer."""
        ...

    async def create_quote(self, draft: QuoteDraft) -> Quote:
        """Create a quote in the ERP and return it with its id."""
        ...

    async def create_order(self, draft: QuoteDraft) -> Order:
        """Create an order in the ERP and return it with its id."""
        ...


__all__ = ["ERP"]
