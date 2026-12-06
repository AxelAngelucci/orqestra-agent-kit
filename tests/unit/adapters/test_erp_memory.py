"""Tests for the in-memory ERP adapter and its demo-catalogue loader."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
from tests.contract import suite as conformance

from agent_kit.adapters.erp.memory import EMBEDDED_DEMO_DATA, MemoryERP, load_erp_data
from agent_kit.domain import QuoteDraft
from agent_kit.ports import ERP

REPO_CONFIG = Path(__file__).resolve().parents[3] / "config" / "erp" / "memory.yaml"


def test_memory_erp_satisfies_the_erp_port() -> None:
    assert isinstance(MemoryERP(), ERP)


def test_memory_erp_is_seeded_from_the_demo_config() -> None:
    data = load_erp_data(REPO_CONFIG)

    products = data["products"]
    assert [product["id"] for product in products] == [
        "sedan-comfort",
        "suv-family",
        "pickup-work",
    ]
    assert all(Decimal(str(product["price"])) > 0 for product in products)
    assert data["orders"] and data["balances"], "the demo needs an order and a balance"


def test_memory_erp_config_and_embedded_demo_do_not_drift() -> None:
    from_file = load_erp_data(REPO_CONFIG)

    assert from_file == EMBEDDED_DEMO_DATA, "keep config/erp/memory.yaml and the fallback in sync"


async def test_memory_erp_falls_back_to_the_embedded_demo_when_the_file_is_missing(
    tmp_path: Path,
) -> None:
    data = load_erp_data(tmp_path / "does-not-exist.yaml")

    assert data == EMBEDDED_DEMO_DATA
    erp = MemoryERP.from_config(tmp_path / "does-not-exist.yaml")
    level = await erp.stock("sedan-comfort")
    assert level.quantity == 3


def test_memory_erp_rejects_a_malformed_catalogue(tmp_path: Path) -> None:
    broken = tmp_path / "memory.yaml"
    broken.write_text("- just a list\n", encoding="utf-8")

    with pytest.raises(ValueError):
        load_erp_data(broken)


async def test_memory_erp_conformance() -> None:
    erp = MemoryERP(load_erp_data(REPO_CONFIG))

    await conformance.check_erp(
        erp, product="sedan-comfort", order_id="order-1001", customer_id="cust-1001"
    )


async def test_memory_erp_reports_unavailable_stock() -> None:
    erp = MemoryERP()

    level = await erp.stock("pickup-work")

    assert level.quantity == 0
    assert level.available is False


async def test_memory_erp_keeps_quotes_and_orders_apart() -> None:
    erp = MemoryERP()
    draft = QuoteDraft(
        product="suv-family", quantity=1, customer_id="cust-1001", notes="test drive"
    )

    quote = await erp.create_quote(draft)
    order = await erp.create_order(draft)

    assert quote.id.startswith("quote-")
    assert quote.status == "draft"
    assert quote.draft == draft
    assert order.id.startswith("order-")
    assert order.status == "created"
    assert quote.id != order.id
    assert erp.quotes == [quote]
    assert erp.created_orders == [order]


@pytest.mark.parametrize(
    ("call", "argument"),
    [
        ("stock", "unknown-product"),
        ("price", "unknown-product"),
        ("order_status", "unknown-order"),
        ("balance", "unknown-customer"),
    ],
)
async def test_memory_erp_raises_lookup_error_for_unknown_ids(call: str, argument: str) -> None:
    erp = MemoryERP()

    with pytest.raises(LookupError):
        match call:
            case "stock":
                await erp.stock(argument)
            case "price":
                await erp.price(argument)
            case "order_status":
                await erp.order_status(argument)
            case _:
                await erp.balance(argument)


async def test_memory_erp_rejects_quotes_for_unknown_products() -> None:
    erp = MemoryERP()

    with pytest.raises(LookupError):
        await erp.create_quote(
            QuoteDraft(product="unknown-product", quantity=1, customer_id="cust-1001")
        )
