"""Tests for the configuration-driven REST ERP adapter.

``RestERP`` maps port methods onto arbitrary REST endpoints declared in a YAML
file (``config/erp/rest.example.yaml``); the tests drive a stateful fake of such an
ERP so the default mapping is proven end to end.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from tests.contract import suite as conformance

from agent_kit.adapters.erp.rest import RestERP, RestErpMapping
from agent_kit.domain import QuoteDraft
from agent_kit.ports import ERP

REPO_CONFIG = Path(__file__).resolve().parents[3] / "config" / "erp" / "rest.example.yaml"
BASE_URL = "https://erp.example.com/api/v1"
API_KEY = "erp-test-key"
NOW = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)


class FakeErpApi:
    """Stateful fake of the REST ERP described by ``config/erp/rest.example.yaml``."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.stock_levels: dict[str, int] = {"suv-family": 4, "pickup-work": 0}
        self.prices: dict[str, Decimal] = {
            "suv-family": Decimal("32900.00"),
            "pickup-work": Decimal("28400.00"),
        }
        self.orders: dict[str, dict[str, str]] = {
            "order-1001": {"status": "in_transit", "updated_at": "2026-01-10T15:30:00+00:00"},
        }
        self.balances: dict[str, Decimal] = {"cust-1001": Decimal("1250.50")}
        self.quotes: list[dict[str, Any]] = []
        self.created_orders: list[dict[str, Any]] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path.removeprefix("/api/v1")
        parts = [part for part in path.split("/") if part]
        body = json.loads(request.content) if request.content else {}
        not_found = httpx.Response(404, json={"error": "not found"})

        if request.method == "GET" and parts[:1] == ["products"] and parts[2:] == ["stock"]:
            quantity = self.stock_levels.get(parts[1])
            if quantity is None:
                return not_found
            return httpx.Response(200, json={"data": {"quantity": quantity}})
        if request.method == "GET" and parts[:1] == ["products"] and parts[2:] == ["price"]:
            amount = self.prices.get(parts[1])
            if amount is None:
                return not_found
            return httpx.Response(200, json={"data": {"amount": str(amount), "currency": "USD"}})
        if request.method == "GET" and parts[:1] == ["orders"] and len(parts) == 2:
            order = self.orders.get(parts[1])
            if order is None:
                return not_found
            return httpx.Response(200, json={"data": order})
        if request.method == "GET" and parts[:1] == ["customers"] and parts[2:] == ["balance"]:
            amount = self.balances.get(parts[1])
            if amount is None:
                return not_found
            return httpx.Response(200, json={"data": {"amount": str(amount), "currency": "USD"}})
        if request.method == "POST" and parts == ["quotes"]:
            self.quotes.append(body)
            return httpx.Response(201, json={"data": {"id": f"quote-{len(self.quotes)}"}})
        if request.method == "POST" and parts == ["orders"]:
            self.created_orders.append(body)
            return httpx.Response(201, json={"data": {"id": f"order-{len(self.created_orders)}"}})
        return not_found


@pytest.fixture()
def erp_api() -> Iterator[FakeErpApi]:
    fake = FakeErpApi()
    with respx.mock(assert_all_called=False) as router:
        router.route(url__regex=r"https://erp\.example\.com/.*").mock(side_effect=fake.handle)
        yield fake


def test_example_mapping_declares_every_endpoint() -> None:
    mapping = RestErpMapping.from_yaml(REPO_CONFIG)

    assert set(mapping.endpoints) == {
        "stock",
        "price",
        "order_status",
        "balance",
        "create_quote",
        "create_order",
    }
    assert mapping.auth.header == "X-API-Key"
    assert mapping.currency == "USD"


def test_mapping_rejects_an_incomplete_configuration() -> None:
    with pytest.raises(ValueError, match="order_status"):
        RestErpMapping.model_validate(
            {
                "endpoints": {
                    "stock": {"path": "/stock/{product}", "response_json_path": "data.quantity"},
                    "price": {"path": "/price/{product}", "response_json_path": "data.amount"},
                    "balance": {
                        "path": "/balance/{customer_id}",
                        "response_json_path": "data.amount",
                    },
                    "create_quote": {"method": "POST", "path": "/quotes"},
                    "create_order": {"method": "POST", "path": "/orders"},
                }
            }
        )


def test_rest_erp_satisfies_the_erp_port() -> None:
    assert isinstance(RestERP(BASE_URL, API_KEY, RestErpMapping.from_yaml(REPO_CONFIG)), ERP)


def test_rest_erp_requires_a_base_url() -> None:
    mapping = RestErpMapping.model_validate(
        RestErpMapping.from_yaml(REPO_CONFIG).model_dump() | {"base_url": None}
    )

    with pytest.raises(ValueError, match="base_url"):
        RestERP("", API_KEY, mapping)


async def test_rest_erp_conformance(erp_api: FakeErpApi) -> None:
    erp = RestERP(BASE_URL, API_KEY, REPO_CONFIG)

    await conformance.check_erp(
        erp, product="suv-family", order_id="order-1001", customer_id="cust-1001"
    )

    assert all(request.headers["x-api-key"] == API_KEY for request in erp_api.requests)
    stock_call = erp_api.requests[0]
    assert stock_call.url.params["warehouse"] == "main", "params come from the mapping"
    assert stock_call.url.path == "/api/v1/products/suv-family/stock"


async def test_rest_erp_maps_create_payloads(erp_api: FakeErpApi) -> None:
    erp = RestERP(BASE_URL, API_KEY, REPO_CONFIG)
    draft = QuoteDraft(
        product="suv-family", quantity=2, customer_id="cust-1001", notes="weekend test drive"
    )

    quote = await erp.create_quote(draft)
    order = await erp.create_order(draft)

    assert quote.id == "quote-1"
    assert order.id == "order-1"
    assert erp_api.quotes == [
        {
            "product_id": "suv-family",
            "quantity": 2,
            "customer_id": "cust-1001",
            "notes": "weekend test drive",
        }
    ]
    assert erp_api.created_orders[0]["quantity"] == 2


async def test_rest_erp_parses_order_status_and_balance(erp_api: FakeErpApi) -> None:
    erp = RestERP(BASE_URL, API_KEY, REPO_CONFIG)

    status = await erp.order_status("order-1001")
    balance = await erp.balance("cust-1001")

    assert status.status == "in_transit"
    assert status.updated_at == datetime(2026, 1, 10, 15, 30, tzinfo=UTC)
    assert balance.amount == Decimal("1250.50")
    assert balance.currency == "USD"


async def test_rest_erp_maps_any_response_shape() -> None:
    mapping = RestErpMapping.model_validate(
        {
            "base_url": "https://other-erp.example.com",
            "currency": "ARS",
            "auth": {"header": "Authorization", "prefix": "Bearer "},
            "endpoints": {
                "stock": {
                    "path": "/inventory",
                    "method": "GET",
                    "params": {"sku": "{product}", "unit": "pieces"},
                    "response_json_path": "result.items.0.qty",
                },
                "price": {
                    "path": "/catalog/{product}",
                    "response_json_path": "result.items.0.unit_price",
                },
                "order_status": {"path": "/orders/{order_id}", "response_json_path": "state"},
                "balance": {"path": "/customers/{customer_id}", "response_json_path": "debt"},
                "create_quote": {
                    "path": "/quotes",
                    "method": "POST",
                    "body": {"sku": "{product}", "units": "{quantity}"},
                    "response_json_path": "id",
                },
                "create_order": {
                    "path": "/sales",
                    "method": "POST",
                    "body": {"sku": "{product}"},
                    "response_json_path": "id",
                },
            },
        }
    )

    with respx.mock(assert_all_called=False) as router:
        router.get("https://other-erp.example.com/inventory").mock(
            return_value=httpx.Response(200, json={"result": {"items": [{"qty": 7}]}})
        )
        router.get("https://other-erp.example.com/catalog/suv").mock(
            return_value=httpx.Response(
                200, json={"result": {"items": [{"unit_price": "1200.00"}]}}
            )
        )
        router.get("https://other-erp.example.com/orders/o-1").mock(
            return_value=httpx.Response(200, json={"state": "shipped"})
        )
        router.get("https://other-erp.example.com/customers/c-1").mock(
            return_value=httpx.Response(200, json={"debt": "300.00"})
        )
        router.post("https://other-erp.example.com/quotes").mock(
            return_value=httpx.Response(201, json={"id": "q-9"})
        )
        router.post("https://other-erp.example.com/sales").mock(
            return_value=httpx.Response(201, json={"id": "s-9"})
        )

        erp = RestERP("", "secret", mapping)

        level = await erp.stock("suv")
        priced = await erp.price("suv")
        status = await erp.order_status("o-1")
        balance = await erp.balance("c-1")
        quote = await erp.create_quote(
            QuoteDraft(product="suv", quantity=3, customer_id="c-1", notes="")
        )
        order = await erp.create_order(QuoteDraft(product="suv", quantity=1, customer_id="c-1"))

        inventory_call = router.calls[0].request
        assert inventory_call.url.params["sku"] == "suv"
        assert inventory_call.url.params["unit"] == "pieces"
        assert inventory_call.headers["authorization"] == "Bearer secret"

        quote_call = router.calls[4].request
        assert json.loads(quote_call.content) == {"sku": "suv", "units": 3}

    assert level.quantity == 7
    assert level.available is True
    assert priced.amount == Decimal("1200.00")
    assert priced.currency == "ARS", "currency falls back to the mapping default"
    assert status.status == "shipped"
    assert balance.amount == Decimal("300.00")
    assert quote.id == "q-9"
    assert order.id == "s-9"
    assert order.product == "suv"
    assert order.quantity == 1


@pytest.mark.parametrize(
    ("call", "argument"),
    [("stock", "unknown-product"), ("price", "unknown-product"), ("order_status", "unknown")],
)
async def test_rest_erp_raises_lookup_error_on_not_found(
    erp_api: FakeErpApi, call: str, argument: str
) -> None:
    erp = RestERP(BASE_URL, API_KEY, REPO_CONFIG)

    with pytest.raises(LookupError):
        match call:
            case "stock":
                await erp.stock(argument)
            case "price":
                await erp.price(argument)
            case _:
                await erp.order_status(argument)


async def test_rest_erp_reports_a_malformed_response() -> None:
    mapping = RestErpMapping.model_validate(
        {
            "base_url": "https://erp.example.com",
            "endpoints": {
                "stock": {"path": "/stock/{product}", "response_json_path": "data.quantity"},
                "price": {"path": "/price/{product}", "response_json_path": "data.amount"},
                "order_status": {"path": "/orders/{order_id}", "response_json_path": "data.status"},
                "balance": {
                    "path": "/balance/{customer_id}",
                    "response_json_path": "data.amount",
                },
                "create_quote": {"path": "/quotes", "method": "POST"},
                "create_order": {"path": "/orders", "method": "POST"},
            },
        }
    )

    with respx.mock(assert_all_called=False) as router:
        router.get("https://erp.example.com/stock/suv").mock(
            return_value=httpx.Response(200, json={"data": {}})
        )
        erp = RestERP("", API_KEY, mapping)

        with pytest.raises(ValueError, match=r"data\.quantity"):
            await erp.stock("suv")
