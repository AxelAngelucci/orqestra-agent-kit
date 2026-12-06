"""In-memory ERP adapter seeded from ``config/erp/memory.yaml``.

The demo is the concesionaria from the walkthrough: three vehicles with stock and
prices, two orders and two customer balances. The same catalogue is embedded in
this module so a deployment (or a test) that runs without the ``config`` directory
still boots; ``load_erp_data`` prefers the YAML file when it exists and keeps both
copies in sync (a test fails when they drift).
"""

from __future__ import annotations

import copy
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml

from agent_kit.domain.erp import Money, Order, OrderStatus, ProductPrice, Quote, StockLevel
from agent_kit.domain.tools import QuoteDraft

#: Catalogue read by ``MemoryERP()``/``from_config()`` when no path is given.
DEFAULT_CONFIG_PATH = Path("config/erp/memory.yaml")

#: Fallback catalogue, used when the YAML file is missing. Keep it equal to
#: ``config/erp/memory.yaml``.
EMBEDDED_DEMO_DATA: dict[str, Any] = {
    "currency": "USD",
    "products": [
        {
            "id": "sedan-comfort",
            "name": "Sedan Comfort 1.6",
            "stock": 3,
            "price": "21500.00",
        },
        {
            "id": "suv-family",
            "name": "SUV Familiar 2.0",
            "stock": 1,
            "price": "32900.00",
        },
        {
            "id": "pickup-work",
            "name": "Pickup Work 4x4",
            "stock": 0,
            "price": "28400.00",
        },
    ],
    "orders": [
        {
            "id": "order-1001",
            "status": "in_transit",
            "updated_at": "2026-01-10T15:30:00+00:00",
        },
        {
            "id": "order-1002",
            "status": "delivered",
            "updated_at": "2025-12-20T10:00:00+00:00",
        },
    ],
    "balances": [
        {"customer_id": "cust-1001", "amount": "1250.50"},
        {"customer_id": "cust-1002", "amount": "0.00"},
    ],
}


def load_erp_data(path: str | Path | None = None) -> dict[str, Any]:
    """Load the demo catalogue from ``path``, falling back to the embedded copy.

    Raises:
        ValueError: when the file exists but is not a mapping with a product list.
    """
    location = Path(path) if path is not None else DEFAULT_CONFIG_PATH
    if not location.is_file():
        return copy.deepcopy(EMBEDDED_DEMO_DATA)

    raw: Any = yaml.safe_load(location.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"{location} must contain a YAML mapping of ERP data")
    if not isinstance(raw.get("products"), list):
        raise ValueError(f"{location} must declare a list of products")
    return raw


class MemoryERP:
    """``ERP`` demo backend backed by a dictionary catalogue.

    ``quotes`` and ``created_orders`` keep what the adapter created, so admin views
    and the follow-up jobs can show the documents the agent generated.
    """

    def __init__(self, data: dict[str, Any] | None = None) -> None:
        payload = copy.deepcopy(data) if data is not None else load_erp_data()
        self.currency: str = str(payload.get("currency") or "USD")
        products = payload.get("products")
        if not isinstance(products, list):
            raise ValueError("ERP data must declare a list of products")
        self._products: dict[str, dict[str, Any]] = {
            str(entry["id"]): entry
            for entry in products
            if isinstance(entry, dict) and "id" in entry
        }
        self._orders: dict[str, dict[str, Any]] = {
            str(entry["id"]): entry
            for entry in payload.get("orders") or []
            if isinstance(entry, dict) and "id" in entry
        }
        self._balances: dict[str, dict[str, Any]] = {
            str(entry["customer_id"]): entry
            for entry in payload.get("balances") or []
            if isinstance(entry, dict) and "customer_id" in entry
        }
        self.quotes: list[Quote] = []
        self.created_orders: list[Order] = []

    @classmethod
    def from_config(cls, path: str | Path | None = None) -> MemoryERP:
        """Build the adapter from a YAML catalogue (embedded demo when missing)."""
        return cls(load_erp_data(path))

    async def stock(self, product: str) -> StockLevel:
        entry = self._product(product)
        quantity = int(entry.get("stock") or 0)
        return StockLevel(product=product, quantity=quantity, available=quantity > 0)

    async def price(self, product: str) -> ProductPrice:
        entry = self._product(product)
        return ProductPrice(
            product=product,
            amount=Decimal(str(entry["price"])),
            currency=str(entry.get("currency") or self.currency),
        )

    async def order_status(self, order_id: str) -> OrderStatus:
        entry = self._orders.get(order_id)
        if entry is None:
            raise LookupError(f"unknown order: {order_id}")
        return OrderStatus(
            order_id=order_id,
            status=str(entry.get("status") or "unknown"),
            updated_at=_parse_timestamp(entry.get("updated_at")),
        )

    async def balance(self, customer_id: str) -> Money:
        entry = self._balances.get(customer_id)
        if entry is None:
            raise LookupError(f"unknown customer: {customer_id}")
        return Money(
            amount=Decimal(str(entry["amount"])),
            currency=str(entry.get("currency") or self.currency),
        )

    async def create_quote(self, draft: QuoteDraft) -> Quote:
        self._product(draft.product)
        quote = Quote(id=self._next_id("quote", {quote.id for quote in self.quotes}), draft=draft)
        self.quotes.append(quote)
        return quote

    async def create_order(self, draft: QuoteDraft) -> Order:
        self._product(draft.product)
        taken = set(self._orders) | {order.id for order in self.created_orders}
        order = Order(
            id=self._next_id("order", taken),
            product=draft.product,
            quantity=draft.quantity,
            customer_id=draft.customer_id,
        )
        self.created_orders.append(order)
        return order

    def product_ids(self) -> set[str]:
        """Ids of the products in the catalogue."""
        return set(self._products)

    def _product(self, product: str) -> dict[str, Any]:
        try:
            return self._products[product]
        except KeyError:
            raise LookupError(f"unknown product: {product}") from None

    @staticmethod
    def _next_id(prefix: str, taken: set[str]) -> str:
        sequence = len(taken) + 1
        while f"{prefix}-{sequence}" in taken:
            sequence += 1
        return f"{prefix}-{sequence}"


def _parse_timestamp(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(str(value))


__all__ = [
    "DEFAULT_CONFIG_PATH",
    "EMBEDDED_DEMO_DATA",
    "MemoryERP",
    "load_erp_data",
]
