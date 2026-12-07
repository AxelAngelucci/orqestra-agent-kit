"""ERP adapters: demo catalogue, no ERP, spreadsheet, Google Sheets and REST.

One implementation per deployment, selected with ``ERP_ADAPTER``: ``memory`` (the demo
catalogue, default), ``none`` (no ERP at all), ``excel`` (a workbook or CSV file),
``sheets`` (the tabs of a Google spreadsheet) and ``rest`` (a configuration-driven API).
"""

from __future__ import annotations

from agent_kit.adapters.erp.excel import ExcelERP
from agent_kit.adapters.erp.memory import EMBEDDED_DEMO_DATA, MemoryERP, load_erp_data
from agent_kit.adapters.erp.none import NoERP
from agent_kit.adapters.erp.rest import RestERP, RestErpMapping
from agent_kit.adapters.erp.sheets import SheetsERP

__all__ = [
    "EMBEDDED_DEMO_DATA",
    "ExcelERP",
    "MemoryERP",
    "NoERP",
    "RestERP",
    "RestErpMapping",
    "SheetsERP",
    "load_erp_data",
]
