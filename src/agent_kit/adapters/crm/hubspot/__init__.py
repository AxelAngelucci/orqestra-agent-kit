"""HubSpot CRM adapter: ``HubSpotCRM`` over the CRM v3 REST API.

``client`` holds the thin HTTP client (endpoints, auth header, error mapping) and
``crm`` the port implementation (properties, contact mapping, notes).
"""

from __future__ import annotations

from agent_kit.adapters.crm.hubspot.client import HubSpotClient, HubSpotError
from agent_kit.adapters.crm.hubspot.crm import HubSpotCRM

__all__ = ["HubSpotCRM", "HubSpotClient", "HubSpotError"]
