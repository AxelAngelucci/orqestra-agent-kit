"""Value objects exchanged with the ERP port."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from agent_kit.domain.tools import QuoteDraft


@dataclass(frozen=True, slots=True)
class Money:
    """An amount in a currency."""

    amount: Decimal
    currency: str = "USD"


@dataclass(frozen=True, slots=True)
class StockLevel:
    """Stock availability for one product."""

    product: str
    quantity: int
    available: bool


@dataclass(frozen=True, slots=True)
class ProductPrice:
    """List price of one product."""

    product: str
    amount: Decimal
    currency: str


@dataclass(frozen=True, slots=True)
class OrderStatus:
    """Status of an existing order, as reported by the ERP."""

    order_id: str
    status: str
    updated_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class Quote:
    """A quote created in the ERP from a draft."""

    id: str
    draft: QuoteDraft
    status: str = "draft"


@dataclass(frozen=True, slots=True)
class Order:
    """An order created in the ERP from a quote draft."""

    id: str
    product: str
    quantity: int
    customer_id: str
    status: str = "created"


__all__ = ["Money", "Order", "OrderStatus", "ProductPrice", "Quote", "StockLevel"]
