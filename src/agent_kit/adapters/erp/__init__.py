"""ERP adapters: in-memory demo catalogue and a configuration-driven REST client."""

from __future__ import annotations

from agent_kit.adapters.erp.memory import EMBEDDED_DEMO_DATA, MemoryERP, load_erp_data
from agent_kit.adapters.erp.rest import RestERP, RestErpMapping

__all__ = [
    "EMBEDDED_DEMO_DATA",
    "MemoryERP",
    "RestERP",
    "RestErpMapping",
    "load_erp_data",
]
