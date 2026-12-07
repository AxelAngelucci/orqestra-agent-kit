"""Google Sheets ERP: the same spreadsheet layout, read from Drive.

The stock list of a small business usually lives in a shared Google Sheet, not in an ERP.
This adapter reads the three tabs documented in :mod:`agent_kit.adapters.erp.layout` with
the Sheets API v4 ``values.get`` call, authenticated as a service account (share the
spreadsheet with the service account address, read-only is enough), and serves them
through the ``ERP`` port.

The tabs are cached for ``reload_seconds`` (default :data:`DEFAULT_RELOAD_SECONDS`), so a
conversation does not spend four HTTP requests per question; editing the sheet is picked
up by the next window without a restart. A missing tab raises ``LookupError`` naming the
tab: the sheet is the source of truth, so a renamed tab must fail loudly.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Mapping, Sequence
from typing import Any
from urllib.parse import quote as url_quote

import httpx

from agent_kit.adapters.erp.layout import REQUIRED_TABS, data_from_tables
from agent_kit.adapters.erp.memory import MemoryERP
from agent_kit.adapters.erp.service_account import ServiceAccountAuth
from agent_kit.adapters.kb.loaders import Table
from agent_kit.domain.erp import Money, Order, OrderStatus, ProductPrice, Quote, StockLevel
from agent_kit.domain.tools import QuoteDraft

logger = logging.getLogger(__name__)

#: Sheets API root (a spreadsheet id and ``/values/<tab>`` are appended).
API_BASE = "https://sheets.googleapis.com/v4/spreadsheets"

#: Read-only scope: the agent never writes to the sheet.
SHEETS_SCOPE = "https://www.googleapis.com/auth/spreadsheets.readonly"

#: Seconds the tabs are trusted before they are fetched again.
DEFAULT_RELOAD_SECONDS = 300


class SheetsERP:
    """``ERP`` port over the tabs of one Google spreadsheet.

    Args:
        spreadsheet_id: id from the sheet URL (``/spreadsheets/d/<id>/edit``).
        credentials_file: service-account JSON key shared with the spreadsheet.
        http: client used for the token and the ``values.get`` calls.
        reload_seconds: cache window of the tabs.
        clock: monotonic clock, injected by tests that move time by hand.
        api_base: API root override, for tests and for a proxy.
    """

    def __init__(
        self,
        spreadsheet_id: str,
        credentials_file: str,
        *,
        http: httpx.AsyncClient,
        reload_seconds: int = DEFAULT_RELOAD_SECONDS,
        clock: Callable[[], float] | None = None,
        api_base: str = API_BASE,
        token_uri: str | None = None,
    ) -> None:
        self.spreadsheet_id = spreadsheet_id
        self._auth = ServiceAccountAuth(credentials_file, SHEETS_SCOPE, http, token_uri=token_uri)
        self._http = http
        self._reload_seconds = float(reload_seconds)
        self._clock = clock or time.monotonic
        self._api_base = api_base.rstrip("/")
        self._erp: MemoryERP | None = None
        self._loaded_at = float("-inf")

    # --- tabs -------------------------------------------------------------

    async def _catalogue(self) -> MemoryERP:
        """The catalogue of the spreadsheet, fetched again when the window elapsed."""
        now = self._clock()
        if self._erp is not None and now - self._loaded_at < self._reload_seconds:
            return self._erp
        tables = {tab: await self._table(tab) for tab in REQUIRED_TABS}
        erp = MemoryERP(data_from_tables(tables, source=self._label))
        if self._erp is not None:
            # Quotes and orders created since the last fetch stay valid.
            erp.quotes.extend(self._erp.quotes)
            erp.created_orders.extend(self._erp.created_orders)
        self._erp = erp
        self._loaded_at = now
        return erp

    async def _table(self, tab: str) -> Table:
        """Rows of one tab, as a table the layout understands."""
        token = await self._auth.token()
        response = await self._http.get(
            f"{self._api_base}/{self.spreadsheet_id}/values/{url_quote(tab)}",
            params={"majorDimension": "ROWS", "valueRenderOption": "UNFORMATTED_VALUE"},
            headers={"Authorization": f"Bearer {token}"},
        )
        if self._is_missing_tab(response):
            raise LookupError(
                f"{self._label} has no '{tab}' tab; the layout needs "
                f"{', '.join(REQUIRED_TABS)} (check the spreadsheet id and the tab names)"
            )
        response.raise_for_status()
        payload: Any = response.json()
        if not isinstance(payload, dict):
            raise ValueError(f"unexpected Google Sheets answer for '{tab}': {payload!r}")
        rows = payload.get("values") or []
        if not isinstance(rows, Sequence):
            raise ValueError(f"Google Sheets returned a malformed '{tab}' tab")
        return Table.from_rows(rows)

    @property
    def _label(self) -> str:
        return f"spreadsheet {self.spreadsheet_id}"

    @staticmethod
    def _is_missing_tab(response: httpx.Response) -> bool:
        """Whether Google answered "there is no such tab" instead of a real failure."""
        if response.status_code == 404:
            return True
        if response.status_code != 400:
            return False
        try:
            payload: Any = response.json()
        except ValueError:
            return False
        error = payload.get("error") if isinstance(payload, Mapping) else None
        message = str(error.get("message") if isinstance(error, Mapping) else "").casefold()
        return "unable to parse range" in message or "not found" in message

    # --- ERP port ---------------------------------------------------------

    async def stock(self, product: str) -> StockLevel:
        return await (await self._catalogue()).stock(product)

    async def price(self, product: str) -> ProductPrice:
        return await (await self._catalogue()).price(product)

    async def order_status(self, order_id: str) -> OrderStatus:
        return await (await self._catalogue()).order_status(order_id)

    async def balance(self, customer_id: str) -> Money:
        return await (await self._catalogue()).balance(customer_id)

    async def create_quote(self, draft: QuoteDraft) -> Quote:
        return await (await self._catalogue()).create_quote(draft)

    async def create_order(self, draft: QuoteDraft) -> Order:
        return await (await self._catalogue()).create_order(draft)


__all__ = ["API_BASE", "DEFAULT_RELOAD_SECONDS", "SHEETS_SCOPE", "SheetsERP"]
