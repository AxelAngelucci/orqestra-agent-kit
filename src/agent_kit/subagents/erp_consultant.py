"""The ERP consultant subagent: read-only answers that always name their source."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from agent_kit.ports import ERP


@dataclass(frozen=True, slots=True)
class ERPAnswer:
    """One answer plus the ERP query that produced it."""

    text: str
    data_source: str
    data: dict[str, Any] = field(default_factory=dict)


class ERPConsultant:
    """Answers stock, price, order and balance questions from the ERP port."""

    def __init__(self, erp: ERP) -> None:
        self._erp = erp

    async def stock(self, product: str) -> ERPAnswer:
        """How many units of ``product`` are available."""
        level = await self._erp.stock(product)
        if level.available:
            text = f"Hay {level.quantity} unidades de {level.product} disponibles."
        else:
            text = f"Por ahora estamos sin stock de {level.product}."
        return ERPAnswer(
            text=text,
            data_source="erp.stock",
            data={
                "product": level.product,
                "quantity": level.quantity,
                "available": level.available,
            },
        )

    async def price(self, product: str) -> ERPAnswer:
        """The list price of ``product``."""
        price = await self._erp.price(product)
        amount = f"{price.amount:.2f}"
        return ERPAnswer(
            text=f"El precio de lista de {price.product} es {amount} {price.currency}.",
            data_source="erp.price",
            data={"product": price.product, "amount": amount, "currency": price.currency},
        )

    async def order_status(self, order_id: str) -> ERPAnswer:
        """The current status of an order."""
        status = await self._erp.order_status(order_id)
        return ERPAnswer(
            text=f"El pedido {status.order_id} está en estado {status.status}.",
            data_source="erp.order_status",
            data={"order_id": status.order_id, "status": status.status},
        )

    async def balance(self, customer_id: str) -> ERPAnswer:
        """The outstanding balance of a customer."""
        balance = await self._erp.balance(customer_id)
        amount = f"{balance.amount:.2f}"
        return ERPAnswer(
            text=f"El saldo pendiente es de {amount} {balance.currency}.",
            data_source="erp.balance",
            data={"customer_id": customer_id, "amount": amount, "currency": balance.currency},
        )


__all__ = ["ERPAnswer", "ERPConsultant"]
