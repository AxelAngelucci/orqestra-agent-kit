"""The ERP consultant subagent: read-only answers that always name their source.

The answer text is a prompt block (``prompts/consultar-erp.md``): it carries the fact,
the source it came from and the rules the model must follow when the ERP has no data.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from agent_kit.agent.prompts import PromptLibrary, default_prompts
from agent_kit.ports import ERP


@dataclass(frozen=True, slots=True)
class ERPAnswer:
    """One answer plus the ERP query that produced it."""

    text: str
    data_source: str
    data: dict[str, Any] = field(default_factory=dict)


class ERPConsultant:
    """Answers stock, price, order and balance questions from the ERP port."""

    def __init__(self, erp: ERP, *, prompts: PromptLibrary | None = None) -> None:
        self._erp = erp
        self._prompts = prompts

    @property
    def prompts(self) -> PromptLibrary:
        """The prompt templates, loaded from ``prompts/`` when none were injected."""
        if self._prompts is None:
            self._prompts = default_prompts()
        return self._prompts

    def _text(self, consulta: str, objeto: str, dato: str, fuente: str) -> str:
        """Render the answer block naming the source of the data."""
        return self.prompts.render(
            "consultar-erp", consulta=consulta, objeto=objeto, dato=dato, fuente=fuente
        )

    async def stock(self, product: str) -> ERPAnswer:
        """How many units of ``product`` are available."""
        level = await self._erp.stock(product)
        dato = f"{level.quantity} unidades disponibles" if level.available else "sin stock"
        return ERPAnswer(
            text=self._text("stock", level.product, dato, "erp.stock"),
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
            text=self._text(
                "precio de lista", price.product, f"{amount} {price.currency}", "erp.price"
            ),
            data_source="erp.price",
            data={"product": price.product, "amount": amount, "currency": price.currency},
        )

    async def order_status(self, order_id: str) -> ERPAnswer:
        """The current status of an order."""
        status = await self._erp.order_status(order_id)
        return ERPAnswer(
            text=self._text(
                "estado del pedido", status.order_id, f"estado {status.status}", "erp.order_status"
            ),
            data_source="erp.order_status",
            data={"order_id": status.order_id, "status": status.status},
        )

    async def balance(self, customer_id: str) -> ERPAnswer:
        """The outstanding balance of a customer."""
        balance = await self._erp.balance(customer_id)
        amount = f"{balance.amount:.2f}"
        return ERPAnswer(
            text=self._text(
                "saldo pendiente", customer_id, f"{amount} {balance.currency}", "erp.balance"
            ),
            data_source="erp.balance",
            data={"customer_id": customer_id, "amount": amount, "currency": balance.currency},
        )


__all__ = ["ERPAnswer", "ERPConsultant"]
