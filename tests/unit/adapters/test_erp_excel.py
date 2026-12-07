"""Tests for the spreadsheet ERP adapter (``.xlsx`` tabs and single-table CSV).

The workbook layout is the one documented in ``config/erp/README.md``: a ``productos``
tab (``sku``, ``nombre``, ``stock``, ``precio``, optional ``moneda``), a ``pedidos`` tab
(``id``, ``cliente``, ``estado``, ``total``) and a ``saldos`` tab (``cliente``,
``saldo``, optional ``moneda``). A ``.csv``/``.tsv`` file is one ``productos`` table.
"""

from __future__ import annotations

import os
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from openpyxl import Workbook
from tests.contract import suite as conformance

from agent_kit.adapters.erp.excel import ExcelERP
from agent_kit.adapters.kb.loaders import LoaderError
from agent_kit.ports import ERP

REPO_CSV = Path(__file__).resolve().parents[3] / "config" / "erp" / "productos.example.csv"

PRODUCTS: list[list[Any]] = [
    ["sku", "nombre", "stock", "precio", "moneda"],
    ["sedan", "Sedan Comfort 1.6", 3, "21500.00", "USD"],
    ["suv", "SUV Familiar 2.0", 0, "32900.00", "USD"],
]
ORDERS: list[list[Any]] = [
    ["id", "cliente", "estado", "total"],
    ["order-1", "cust-1", "in_transit", "21500.00"],
]
BALANCES: list[list[Any]] = [
    ["cliente", "saldo", "moneda"],
    ["cust-1", "1250.50", "USD"],
]


def write_workbook(
    path: Path,
    *,
    products: list[list[Any]] | None = PRODUCTS,
    orders: list[list[Any]] | None = ORDERS,
    balances: list[list[Any]] | None = BALANCES,
) -> Path:
    """Write the three tabs of a workbook, skipping the ones passed as ``None``."""
    workbook = Workbook()
    workbook.remove(workbook.active)
    for name, rows in (
        ("productos", products),
        ("pedidos", orders),
        ("saldos", balances),
    ):
        if rows is None:
            continue
        sheet = workbook.create_sheet(name)
        for row in rows:
            sheet.append(row)
    workbook.save(path)
    return path


@pytest.fixture
def workbook(tmp_path: Path) -> Path:
    return write_workbook(tmp_path / "erp.xlsx")


def test_excel_erp_satisfies_the_erp_port(workbook: Path) -> None:
    assert isinstance(ExcelERP(workbook), ERP)


async def test_excel_erp_conformance(workbook: Path) -> None:
    erp = ExcelERP(workbook)

    await conformance.check_erp(erp, product="sedan", order_id="order-1", customer_id="cust-1")


async def test_excel_erp_keeps_the_price_text_of_the_workbook(workbook: Path) -> None:
    erp = ExcelERP(workbook)

    priced = await erp.price("sedan")
    balance = await erp.balance("cust-1")

    assert priced.amount == Decimal("21500.00")
    assert priced.currency == "USD"
    assert balance.amount == Decimal("1250.50")


async def test_excel_erp_reports_the_order_status_of_a_row(workbook: Path) -> None:
    erp = ExcelERP(workbook)

    status = await erp.order_status("order-1")

    assert status.status == "in_transit"


async def test_excel_erp_loads_the_shipped_example_csv() -> None:
    erp = ExcelERP(REPO_CSV)

    level = await erp.stock("sedan-comfort")
    priced = await erp.price("suv-family")

    assert level.quantity == 3
    assert level.available is True
    assert priced.amount == Decimal("32900.00")
    with pytest.raises(LookupError):
        await erp.balance("cust-1001")  # a products-only file has no balances


async def test_excel_erp_reads_a_tsv_file(tmp_path: Path) -> None:
    table = tmp_path / "stock.tsv"
    table.write_text("sku\tnombre\tstock\tprecio\nsedan\tSedan\t2\t1000.00\n", encoding="utf-8")

    erp = ExcelERP(table)

    level = await erp.stock("sedan")
    assert level.quantity == 2


def test_excel_erp_raises_lookup_error_when_a_tab_is_missing(tmp_path: Path) -> None:
    path = write_workbook(tmp_path / "erp.xlsx", balances=None)

    with pytest.raises(LookupError, match="saldos"):
        ExcelERP(path)


def test_excel_erp_names_the_column_a_row_needs(tmp_path: Path) -> None:
    path = write_workbook(
        tmp_path / "erp.xlsx", products=[["sku", "nombre"], ["sedan", "Sedan Comfort"]]
    )

    with pytest.raises(ValueError, match="precio"):
        ExcelERP(path)


def test_excel_erp_rejects_a_missing_file(tmp_path: Path) -> None:
    with pytest.raises(LoaderError, match="not found"):
        ExcelERP(tmp_path / "nowhere.xlsx")


def test_excel_erp_rejects_an_unsupported_format(tmp_path: Path) -> None:
    path = tmp_path / "erp.json"
    path.write_text("{}", encoding="utf-8")

    with pytest.raises(LoaderError, match="unsupported"):
        ExcelERP(path)


async def test_excel_erp_keeps_the_snapshot_inside_the_reload_window(workbook: Path) -> None:
    clock = FakeClock()
    erp = ExcelERP(workbook, reload_seconds=300, clock=clock)

    assert (await erp.stock("sedan")).quantity == 3
    write_workbook(
        workbook,
        products=[["sku", "nombre", "stock", "precio"], ["sedan", "Sedan Comfort", 7, "21500.00"]],
    )
    clock.advance(120)

    assert (await erp.stock("sedan")).quantity == 3, "the snapshot is reused inside the window"


async def test_excel_erp_reloads_when_the_file_changed(workbook: Path) -> None:
    clock = FakeClock()
    erp = ExcelERP(workbook, reload_seconds=300, clock=clock)
    assert (await erp.stock("sedan")).quantity == 3

    write_workbook(
        workbook,
        products=[["sku", "nombre", "stock", "precio"], ["sedan", "Sedan Comfort", 7, "21500.00"]],
    )
    clock.advance(301)

    assert (await erp.stock("sedan")).quantity == 7


async def test_excel_erp_keeps_the_snapshot_when_the_file_did_not_change(workbook: Path) -> None:
    clock = FakeClock()
    stamp = 1_700_000_000
    os.utime(workbook, (stamp, stamp))
    erp = ExcelERP(workbook, reload_seconds=0, clock=clock)

    assert (await erp.stock("sedan")).quantity == 3
    os.utime(workbook, (stamp, stamp))
    clock.advance(10)

    assert (await erp.stock("sedan")).quantity == 3


class FakeClock:
    """Monotonic clock the reload tests move by hand."""

    def __init__(self, start: float = 1000.0) -> None:
        self._now = start

    def __call__(self) -> float:
        return self._now

    def advance(self, seconds: float) -> None:
        self._now += seconds
