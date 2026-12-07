"""Spreadsheet ERP: read the catalogue from a workbook or a CSV file.

A small business rarely has an ERP and almost always has a spreadsheet: a stock list in
Excel on someone's Drive, a price list exported as CSV. This adapter turns that file into
the same catalogue the demo adapter serves (see :mod:`agent_kit.adapters.erp.layout` for
the tabs and columns), so the agent answers stock, prices, orders and balances with the
business's own numbers instead of demo data.

Two rules make it usable in production:

* the file is read again when its modification time changed and at most once every
  ``reload_seconds`` (default :data:`DEFAULT_RELOAD_SECONDS`), so editing the sheet is
  enough to update the agent: no restart, no deploy;
* a tab, column or cell the layout needs and the file does not have raises, naming what
  is missing. Inventing a price or a balance is worse than an error.

Quotes and orders created by the agent are kept in memory, exactly like the demo adapter:
a spreadsheet has nowhere to write them, so the write tools stay available and the
document ids are returned to the conversation.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from agent_kit.adapters.erp.layout import (
    PRODUCTS_TAB,
    REQUIRED_TABS,
    data_from_tables,
)
from agent_kit.adapters.erp.memory import MemoryERP
from agent_kit.adapters.kb.loaders import WORKBOOK_EXTENSIONS, Table, read_table
from agent_kit.domain.erp import Money, Order, OrderStatus, ProductPrice, Quote, StockLevel
from agent_kit.domain.tools import QuoteDraft

logger = logging.getLogger(__name__)

#: Seconds a loaded file is trusted before its modification time is checked again.
DEFAULT_RELOAD_SECONDS = 300


class ExcelERP:
    """``ERP`` port over a spreadsheet file (``.xlsx``/``.xlsm`` workbook or CSV/TSV).

    Args:
        path: workbook with the three tabs, or a delimited file with a ``productos`` table.
        reload_seconds: cache window; ``0`` checks the modification time on every call.
        clock: monotonic clock, injected by tests that move time by hand.
    """

    def __init__(
        self,
        path: str | Path,
        *,
        reload_seconds: int = DEFAULT_RELOAD_SECONDS,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._path = Path(path)
        self._reload_seconds = float(reload_seconds)
        self._clock = clock or time.monotonic
        self._erp = MemoryERP(self._read_data())
        self._mtime = self._stat_mtime()
        self._loaded_at = self._clock()

    # --- reloading --------------------------------------------------------

    def reload(self) -> bool:
        """Read the file again if it changed and the cache window elapsed.

        Returns:
            Whether the catalogue was replaced.
        """
        now = self._clock()
        if now - self._loaded_at < self._reload_seconds:
            return False
        mtime = self._stat_mtime()
        if mtime is None or mtime == self._mtime:
            self._loaded_at = now
            return False
        erp = MemoryERP(self._read_data())
        # The documents the agent already created stay valid across a reload.
        erp.quotes.extend(self._erp.quotes)
        erp.created_orders.extend(self._erp.created_orders)
        self._erp = erp
        self._mtime = mtime
        self._loaded_at = now
        logger.info("erp: reloaded %s", self._path)
        return True

    def _stat_mtime(self) -> float | None:
        """Modification time of the file, or ``None`` when it is gone."""
        try:
            return self._path.stat().st_mtime
        except OSError:
            logger.warning("erp: %s is not readable, keeping the last snapshot", self._path)
            return None

    def _read_data(self) -> dict[str, Any]:
        """Read the file and convert it into the catalogue the demo adapter understands."""
        if self._path.suffix.casefold() in WORKBOOK_EXTENSIONS:
            tables: dict[str, Table] = {
                tab: read_table(self._path, sheet=tab) for tab in REQUIRED_TABS
            }
        else:
            tables = {PRODUCTS_TAB: read_table(self._path)}
        return data_from_tables(tables, source=self._path.name)

    # --- ERP port ---------------------------------------------------------

    async def stock(self, product: str) -> StockLevel:
        self.reload()
        return await self._erp.stock(product)

    async def price(self, product: str) -> ProductPrice:
        self.reload()
        return await self._erp.price(product)

    async def order_status(self, order_id: str) -> OrderStatus:
        self.reload()
        return await self._erp.order_status(order_id)

    async def balance(self, customer_id: str) -> Money:
        self.reload()
        return await self._erp.balance(customer_id)

    async def create_quote(self, draft: QuoteDraft) -> Quote:
        self.reload()
        return await self._erp.create_quote(draft)

    async def create_order(self, draft: QuoteDraft) -> Order:
        self.reload()
        return await self._erp.create_order(draft)


__all__ = ["DEFAULT_RELOAD_SECONDS", "ExcelERP"]
