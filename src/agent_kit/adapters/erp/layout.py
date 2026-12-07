"""The spreadsheet layout shared by the Excel and Google Sheets ERP adapters.

A business that keeps its stock, orders and balances in a spreadsheet uses the same
three tabs, whether the file lives on a disk or in Drive:

``productos`` (one row per product)
    ``sku`` (required, the id the agent uses), ``nombre``, ``stock``, ``precio``
    (required), ``moneda`` (optional).
``pedidos`` (one row per order)
    ``id`` (required), ``cliente``, ``estado``, ``total``.
``saldos`` (one row per customer)
    ``cliente`` (required, the customer id), ``saldo`` (required), ``moneda`` (optional).

Both adapters only read the tabs and convert the rows into the catalogue shape the demo
adapter already understands (``MemoryERP`` reads it), so quotes and orders created by
the agent behave exactly like they do with the in-memory ERP.
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from typing import Any

from agent_kit.adapters.kb.loaders import Table

#: Tab holding the product catalogue.
PRODUCTS_TAB = "productos"

#: Tab holding the orders.
ORDERS_TAB = "pedidos"

#: Tab holding the customer balances.
BALANCES_TAB = "saldos"

#: Every tab an ERP workbook is expected to carry.
REQUIRED_TABS: tuple[str, ...] = (PRODUCTS_TAB, ORDERS_TAB, BALANCES_TAB)

#: Currency used when no ``moneda`` cell is filled in.
DEFAULT_CURRENCY = "USD"


def data_from_tables(tables: Mapping[str, Table], *, source: str) -> dict[str, Any]:
    """Convert the tabs of a spreadsheet into ``MemoryERP``-shaped data.

    Args:
        tables: tab name to table; a products-only file passes just ``productos``.
        source: file or spreadsheet name used in the error messages.

    Returns:
        A catalogue with ``currency``, ``products``, ``orders`` and ``balances``.

    Raises:
        ValueError: when a tab lacks a column its rows need, or a row leaves a required
            cell empty (a price, a balance or an id is never invented).
    """
    products = _products(_table(tables, PRODUCTS_TAB, source=source), source=source)
    orders = _orders(tables.get(ORDERS_TAB), source=source)
    balances = _balances(tables.get(BALANCES_TAB), source=source)
    return {
        "currency": _currency(products, balances),
        "products": products,
        "orders": orders,
        "balances": balances,
    }


def _table(tables: Mapping[str, Table], tab: str, *, source: str) -> Table:
    """The table of ``tab``, which the layout requires."""
    table = tables.get(tab)
    if table is None:
        raise LookupError(f"{source} has no '{tab}' tab; the layout needs {_tabs(tables)}")
    return table


def _tabs(tables: Mapping[str, Table]) -> str:
    return ", ".join(sorted(tables)) or "none"


def _products(table: Table, *, source: str) -> list[dict[str, Any]]:
    """Product rows as catalogue entries; ``sku`` and ``precio`` are required."""
    records = _records(table, source=source, tab=PRODUCTS_TAB, required=("sku", "precio"))
    products: list[dict[str, Any]] = []
    for record in records:
        price = _decimal(record["precio"], source=source, tab=PRODUCTS_TAB, row=record)
        entry: dict[str, Any] = {
            "id": record["sku"],
            "name": record.get("nombre") or record["sku"],
            "stock": _quantity(record.get("stock")),
            "price": format(price, "f"),
        }
        currency = record.get("moneda")
        if currency:
            entry["currency"] = currency
        products.append(entry)
    return products


def _orders(table: Table | None, *, source: str) -> list[dict[str, Any]]:
    """Order rows as catalogue entries; ``id`` is required."""
    if table is None:
        return []
    records = _records(table, source=source, tab=ORDERS_TAB, required=("id",))
    orders: list[dict[str, Any]] = []
    for record in records:
        entry: dict[str, Any] = {"id": record["id"], "status": record.get("estado") or "unknown"}
        if record.get("cliente"):
            entry["customer_id"] = record["cliente"]
        if record.get("total"):
            entry["total"] = format(
                _decimal(record["total"], source=source, tab=ORDERS_TAB, row=record), "f"
            )
        orders.append(entry)
    return orders


def _balances(table: Table | None, *, source: str) -> list[dict[str, Any]]:
    """Balance rows as catalogue entries; ``cliente`` and ``saldo`` are required."""
    if table is None:
        return []
    records = _records(table, source=source, tab=BALANCES_TAB, required=("cliente", "saldo"))
    balances: list[dict[str, Any]] = []
    for record in records:
        entry: dict[str, Any] = {
            "customer_id": record["cliente"],
            "amount": format(
                _decimal(record["saldo"], source=source, tab=BALANCES_TAB, row=record), "f"
            ),
        }
        currency = record.get("moneda")
        if currency:
            entry["currency"] = currency
        balances.append(entry)
    return balances


def _records(
    table: Table, *, source: str, tab: str, required: tuple[str, ...]
) -> list[dict[str, str]]:
    """Non-empty records of ``tab``, checking every required column and cell."""
    header = table.normalized_header()
    absent = [column for column in required if column not in header]
    if absent:
        raise ValueError(
            f"{source}: tab '{tab}' needs the column(s) {', '.join(absent)}; "
            f"found {', '.join(header) or 'none'}"
        )
    records: list[dict[str, str]] = []
    for position, record in enumerate(table.records(), start=2):
        empty = [column for column in required if not record.get(column, "").strip()]
        if empty:
            raise ValueError(f"{source}: tab '{tab}' row {position} has no {', '.join(empty)}")
        records.append(record)
    return records


def _currency(products: list[dict[str, Any]], balances: list[dict[str, Any]]) -> str:
    """First currency the sheet spells out, so a single-currency sheet needs no column."""
    for entry in [*products, *balances]:
        currency = entry.get("currency")
        if currency:
            return str(currency)
    return DEFAULT_CURRENCY


def _decimal(value: str, *, source: str, tab: str, row: Mapping[str, str]) -> Decimal:
    """Parse a spreadsheet amount, keeping every digit the cell spells out."""
    try:
        return Decimal(value.strip())
    except (InvalidOperation, ArithmeticError):
        label = row.get("sku") or row.get("id") or row.get("cliente") or "?"
        raise ValueError(
            f"{source}: tab '{tab}' has an invalid amount for {label}: {value!r}"
        ) from None


def _quantity(value: str | None) -> int:
    """Units of an empty ``stock`` cell count as zero: the sheet says there are none."""
    if not value or not value.strip():
        return 0
    try:
        return int(Decimal(value.strip()))
    except (InvalidOperation, ArithmeticError):
        raise ValueError(f"stock is not a number: {value!r}") from None


__all__ = [
    "BALANCES_TAB",
    "DEFAULT_CURRENCY",
    "ORDERS_TAB",
    "PRODUCTS_TAB",
    "REQUIRED_TABS",
    "data_from_tables",
]
