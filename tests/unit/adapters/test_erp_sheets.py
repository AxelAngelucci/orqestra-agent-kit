"""Tests for the Google Sheets ERP adapter (service-account JWT + Sheets API v4).

Google is faked with respx: a token endpoint and one ``values.get`` answer per tab. The
service-account key is generated at test time (shared with the calendar tests), so no
credential is ever committed.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from tests.contract import suite as conformance
from tests.unit.adapters.test_calendar_google import service_account_file as service_account_file

from agent_kit.adapters.erp.sheets import SheetsERP
from agent_kit.ports import ERP

SPREADSHEET_ID = "1AbC-example-spreadsheet"
SHEETS_API = "https://sheets.googleapis.com/v4/spreadsheets"
TOKEN_URI = "https://oauth2.googleapis.com/token"

TABS: dict[str, list[list[str]]] = {
    "productos": [
        ["sku", "nombre", "stock", "precio", "moneda"],
        ["sedan", "Sedan Comfort 1.6", "3", "21500.00", "USD"],
        ["suv", "SUV Familiar 2.0", "0", "32900.00", "USD"],
    ],
    "pedidos": [
        ["id", "cliente", "estado", "total"],
        ["order-1", "cust-1", "in_transit", "21500.00"],
    ],
    "saldos": [
        ["cliente", "saldo", "moneda"],
        ["cust-1", "1250.50", "USD"],
    ],
}


class FakeSheetsApi:
    """Answers ``values.get`` per tab and remembers every request."""

    def __init__(self, tabs: dict[str, list[list[str]]] | None = None) -> None:
        self.tabs = TABS if tabs is None else tabs
        self.requests: list[httpx.Request] = []

    def values(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        tab = request.url.path.rsplit("/values/", 1)[-1]
        rows = self.tabs.get(tab)
        if rows is None:
            return httpx.Response(
                400,
                json={"error": {"code": 400, "message": f"Unable to parse range: {tab}"}},
            )
        return httpx.Response(
            200,
            json={"range": f"{tab}!A1", "majorDimension": "ROWS", "values": rows},
        )


class FakeClock:
    """Monotonic clock the cache tests move by hand."""

    def __init__(self, start: float = 1000.0) -> None:
        self._now = start

    def __call__(self) -> float:
        return self._now

    def advance(self, seconds: float) -> None:
        self._now += seconds


@pytest.fixture
def sheets_route() -> Iterator[tuple[respx.Route, FakeSheetsApi]]:
    api = FakeSheetsApi()
    with respx.mock:
        respx.post(TOKEN_URI).mock(
            return_value=httpx.Response(200, json={"access_token": "ya29.fake", "expires_in": 3600})
        )
        route = respx.route(method="GET", host="sheets.googleapis.com").mock(side_effect=api.values)
        yield route, api


@pytest.fixture
async def http() -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient() as client:
        yield client


def test_sheets_erp_satisfies_the_erp_port(
    http: httpx.AsyncClient, service_account_file: Path
) -> None:
    erp = SheetsERP(SPREADSHEET_ID, service_account_file, http=http)

    assert isinstance(erp, ERP)


async def test_sheets_erp_conformance(
    http: httpx.AsyncClient, service_account_file: Path, sheets_route: tuple[respx.Route, Any]
) -> None:
    erp = SheetsERP(SPREADSHEET_ID, service_account_file, http=http)

    await conformance.check_erp(erp, product="sedan", order_id="order-1", customer_id="cust-1")


async def test_sheets_erp_keeps_the_price_text_of_the_tab(
    http: httpx.AsyncClient, service_account_file: Path, sheets_route: tuple[respx.Route, Any]
) -> None:
    erp = SheetsERP(SPREADSHEET_ID, service_account_file, http=http)

    priced = await erp.price("sedan")

    assert priced.amount == Decimal("21500.00")
    assert priced.currency == "USD"


async def test_sheets_erp_requests_the_three_tabs(
    http: httpx.AsyncClient, service_account_file: Path, sheets_route: tuple[respx.Route, Any]
) -> None:
    route, _ = sheets_route
    erp = SheetsERP(SPREADSHEET_ID, service_account_file, http=http)

    await erp.stock("sedan")

    requested = {request.url.path.rsplit("/values/", 1)[-1] for request in _requests(route)}
    assert requested == set(TABS)
    assert route.call_count == len(TABS)


async def test_sheets_erp_raises_lookup_error_when_a_tab_is_missing(
    http: httpx.AsyncClient, service_account_file: Path
) -> None:
    api = FakeSheetsApi(tabs={"productos": TABS["productos"], "pedidos": TABS["pedidos"]})
    with respx.mock:
        respx.post(TOKEN_URI).mock(
            return_value=httpx.Response(200, json={"access_token": "ya29.fake", "expires_in": 3600})
        )
        respx.route(method="GET", host="sheets.googleapis.com").mock(side_effect=api.values)
        erp = SheetsERP(SPREADSHEET_ID, service_account_file, http=http)

        with pytest.raises(LookupError, match="saldos"):
            await erp.stock("sedan")


async def test_sheets_erp_caches_the_tabs_for_the_reload_window(
    http: httpx.AsyncClient, service_account_file: Path, sheets_route: tuple[respx.Route, Any]
) -> None:
    route, _ = sheets_route
    clock = FakeClock()
    erp = SheetsERP(
        SPREADSHEET_ID, service_account_file, http=http, reload_seconds=300, clock=clock
    )

    await erp.stock("sedan")
    clock.advance(120)
    await erp.stock("sedan")
    assert route.call_count == len(TABS), "inside the window the tabs are not fetched again"

    clock.advance(200)
    await erp.stock("sedan")
    assert route.call_count == 2 * len(TABS)


async def test_sheets_erp_reuses_the_access_token(
    http: httpx.AsyncClient, service_account_file: Path, sheets_route: tuple[respx.Route, Any]
) -> None:
    erp = SheetsERP(SPREADSHEET_ID, service_account_file, http=http, reload_seconds=0)

    await erp.stock("sedan")
    await erp.stock("sedan")

    assert respx.post(TOKEN_URI).call_count == 1


def test_sheets_erp_rejects_a_credentials_file_without_a_key(
    tmp_path: Path, http: httpx.AsyncClient
) -> None:
    broken = tmp_path / "service-account.json"
    broken.write_text(json.dumps({"type": "service_account"}), encoding="utf-8")

    with pytest.raises(ValueError, match="client_email"):
        SheetsERP(SPREADSHEET_ID, broken, http=http)


def _requests(route: respx.Route) -> list[httpx.Request]:
    return [call.request for call in route.calls]
