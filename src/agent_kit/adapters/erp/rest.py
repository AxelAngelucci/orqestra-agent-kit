"""Configuration-driven ``ERP`` adapter for any REST/OpenAPI business system.

Nothing about a concrete ERP is hardcoded: a YAML file describes the base URL, the
authentication header and, for each port operation, the HTTP method, the path (with
``{placeholders}`` filled from the call arguments), the query parameters, the JSON
body and where the answer lives in the response. ``config/erp/rest.example.yaml``
is a complete, working example; copy it, adjust the paths and point
``ERP_CONFIG_PATH`` at it.

Example::

    endpoints:
      stock:
        path: /products/{product}/stock
        method: GET
        params: {warehouse: main}
        response_json_path: data.quantity

Template rules: ``{field}`` is replaced with the call argument of that name. In a
``path`` or a ``params`` value the result is always text; a ``body`` value that is
exactly one placeholder keeps the argument's JSON type (``"{quantity}"`` sends the
number). A value without placeholders is sent literally.

Errors: ``404``/``410`` become ``LookupError`` (unknown product, order or customer);
a response that does not contain the configured field raises ``ValueError`` so a
misconfigured mapping fails loudly instead of inventing data.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

import httpx
import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from agent_kit.domain.erp import Money, Order, OrderStatus, ProductPrice, Quote, StockLevel
from agent_kit.domain.tools import QuoteDraft

#: Operations every ERP mapping must declare.
REQUIRED_ENDPOINTS: frozenset[str] = frozenset(
    {"stock", "price", "order_status", "balance", "create_quote", "create_order"}
)

_FULL_PLACEHOLDER = re.compile(r"^\{(\w+)\}$")


class AuthMapping(BaseModel):
    """How the API key travels: ``{prefix}{api_key}`` in the ``header`` header."""

    model_config = ConfigDict(extra="forbid")

    header: str = "Authorization"
    prefix: str = ""


class EndpointMapping(BaseModel):
    """One HTTP call behind one port operation."""

    model_config = ConfigDict(extra="forbid")

    path: str
    method: Literal["GET", "POST", "PUT", "PATCH"] = "GET"
    params: dict[str, str] = Field(default_factory=dict)
    body: dict[str, str] = Field(default_factory=dict)
    response_json_path: str | None = None
    currency_json_path: str | None = None
    response_map: dict[str, str] = Field(default_factory=dict)


class RestErpMapping(BaseModel):
    """Whole-fleet mapping of the ``ERP`` port onto a REST API."""

    model_config = ConfigDict(extra="forbid")

    base_url: str | None = None
    currency: str = "USD"
    auth: AuthMapping = Field(default_factory=AuthMapping)
    headers: dict[str, str] = Field(default_factory=dict)
    endpoints: dict[str, EndpointMapping]

    @model_validator(mode="after")
    def _require_every_operation(self) -> RestErpMapping:
        missing = sorted(REQUIRED_ENDPOINTS - set(self.endpoints))
        if missing:
            raise ValueError(f"ERP mapping is missing endpoints: {', '.join(missing)}")
        return self

    @classmethod
    def from_yaml(cls, path: str | Path) -> RestErpMapping:
        """Load and validate a mapping file.

        Raises:
            ValueError: when the file is not a YAML mapping or an endpoint is missing.
        """
        location = Path(path)
        raw: Any = yaml.safe_load(location.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError(f"{location} must contain a YAML mapping of ERP endpoints")
        return cls.model_validate(raw)


class RestERP:
    """``ERP`` port driven entirely by a :class:`RestErpMapping`."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        mapping: RestErpMapping | Mapping[str, Any] | str | Path,
        *,
        http: httpx.AsyncClient | None = None,
        timeout: float = 10.0,
    ) -> None:
        self._mapping = _as_mapping(mapping)
        resolved = base_url.strip() or (self._mapping.base_url or "").strip()
        if not resolved:
            raise ValueError("RestERP requires a base_url (argument or mapping 'base_url')")
        self._base_url = resolved.rstrip("/")
        self._api_key = api_key
        self._http = http if http is not None else httpx.AsyncClient(timeout=timeout)

    async def stock(self, product: str) -> StockLevel:
        data = await self._get("stock", {"product": product})
        quantity = int(self._value("stock", data))
        return StockLevel(product=product, quantity=quantity, available=quantity > 0)

    async def price(self, product: str) -> ProductPrice:
        data = await self._get("price", {"product": product})
        return ProductPrice(
            product=product,
            amount=Decimal(str(self._value("price", data))),
            currency=self._currency("price", data),
        )

    async def order_status(self, order_id: str) -> OrderStatus:
        data = await self._get("order_status", {"order_id": order_id})
        updated_at = self._mapped("order_status", data, "updated_at")
        return OrderStatus(
            order_id=order_id,
            status=str(self._value("order_status", data)),
            updated_at=datetime.fromisoformat(str(updated_at)) if updated_at else None,
        )

    async def balance(self, customer_id: str) -> Money:
        data = await self._get("balance", {"customer_id": customer_id})
        return Money(
            amount=Decimal(str(self._value("balance", data))),
            currency=self._currency("balance", data),
        )

    async def create_quote(self, draft: QuoteDraft) -> Quote:
        data = await self._post(
            "create_quote",
            {
                "product": draft.product,
                "quantity": draft.quantity,
                "customer_id": draft.customer_id,
                "notes": draft.notes,
            },
        )
        status = self._mapped("create_quote", data, "status")
        return Quote(
            id=str(self._value("create_quote", data)),
            draft=draft,
            status=str(status) if status else "draft",
        )

    async def create_order(self, draft: QuoteDraft) -> Order:
        data = await self._post(
            "create_order",
            {
                "product": draft.product,
                "quantity": draft.quantity,
                "customer_id": draft.customer_id,
                "notes": draft.notes,
            },
        )
        status = self._mapped("create_order", data, "status")
        return Order(
            id=str(self._value("create_order", data)),
            product=draft.product,
            quantity=draft.quantity,
            customer_id=draft.customer_id,
            status=str(status) if status else "created",
        )

    async def _get(self, operation: str, values: Mapping[str, Any]) -> dict[str, Any]:
        return await self._call(operation, values)

    async def _post(self, operation: str, values: Mapping[str, Any]) -> dict[str, Any]:
        return await self._call(operation, values)

    async def _call(self, operation: str, values: Mapping[str, Any]) -> dict[str, Any]:
        endpoint = self._mapping.endpoints[operation]
        path = _render(endpoint.path, values)
        params = {name: _render(template, values) for name, template in endpoint.params.items()}
        payload = {
            name: _render_value(template, values) for name, template in endpoint.body.items()
        }
        response = await self._http.request(
            endpoint.method,
            f"{self._base_url}{path}",
            params=params or None,
            json=payload if payload else None,
            headers=self._headers(),
        )
        if response.status_code in (404, 410):
            raise LookupError(f"ERP has no such {operation} record: {response.request.url}")
        response.raise_for_status()
        data: Any = response.json()
        if not isinstance(data, dict):
            raise ValueError(f"ERP answer for {operation!r} must be a JSON object")
        return data

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json", **self._mapping.headers}
        if self._api_key:
            auth = self._mapping.auth
            headers[auth.header] = f"{auth.prefix}{self._api_key}"
        return headers

    def _value(self, operation: str, data: dict[str, Any]) -> Any:
        endpoint = self._mapping.endpoints[operation]
        if endpoint.response_json_path is None:
            raise ValueError(f"ERP endpoint {operation!r} needs a response_json_path")
        return _dig(data, endpoint.response_json_path)

    def _mapped(self, operation: str, data: dict[str, Any], field: str) -> Any:
        """Read an optional field declared in ``response_map`` (``None`` when absent)."""
        template = self._mapping.endpoints[operation].response_map.get(field)
        return _dig(data, template, required=False) if template else None

    def _currency(self, operation: str, data: dict[str, Any]) -> str:
        path = self._mapping.endpoints[operation].currency_json_path
        return str(_dig(data, path)) if path else self._mapping.currency


def _as_mapping(mapping: RestErpMapping | Mapping[str, Any] | str | Path) -> RestErpMapping:
    if isinstance(mapping, RestErpMapping):
        return mapping
    if isinstance(mapping, (str, Path)):
        return RestErpMapping.from_yaml(mapping)
    return RestErpMapping.model_validate(mapping)


def _render(template: str, values: Mapping[str, Any]) -> str:
    try:
        return template.format_map({name: _as_text(value) for name, value in values.items()})
    except KeyError as exc:
        raise ValueError(f"ERP mapping template {template!r} uses unknown field {exc}") from None


def _render_value(template: str, values: Mapping[str, Any]) -> Any:
    match = _FULL_PLACEHOLDER.match(template)
    if match is None:
        return _render(template, values)
    name = match.group(1)
    if name not in values:
        raise ValueError(f"ERP mapping template {template!r} uses unknown field {name!r}")
    return values[name]


def _as_text(value: Any) -> str:
    return "" if value is None else str(value)


def _dig(payload: Any, path: str, *, required: bool = True) -> Any:
    """Walk ``path`` (``a.b.0.c``) through the decoded JSON payload.

    When ``required`` is false a missing field simply yields ``None``, which is what
    optional ``response_map`` entries need.
    """
    current = payload
    for part in path.split("."):
        if isinstance(current, Mapping):
            if part not in current:
                if not required:
                    return None
                raise ValueError(f"ERP response has no field {path!r}")
            current = current[part]
        elif isinstance(current, list):
            try:
                current = current[int(part)]
            except (ValueError, IndexError):
                if not required:
                    return None
                raise ValueError(f"ERP response has no field {path!r}") from None
        elif not required:
            return None
        else:
            raise ValueError(f"ERP response has no field {path!r}")
    return current


__all__ = ["REQUIRED_ENDPOINTS", "AuthMapping", "EndpointMapping", "RestERP", "RestErpMapping"]
