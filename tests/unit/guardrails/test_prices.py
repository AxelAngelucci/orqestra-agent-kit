"""The outbound prices rule: a figure is only allowed when the ERP returned it."""

from __future__ import annotations

from tests.unit.guardrails.support import context

from agent_kit.domain import ToolCallRecord, ToolStatus
from agent_kit.guardrails.loader import GuardrailsConfig
from agent_kit.guardrails.outbound.prices_from_erp import (
    PRICE_FROM_ERP,
    PRICE_NOT_FROM_ERP,
    PricesFromErp,
)

PHRASE = "El precio exacto te lo confirma una persona del equipo."


def erp_call(
    *,
    tool: str = "erp_price",
    result: object = None,
    status: ToolStatus = ToolStatus.OK,
) -> ToolCallRecord:
    return ToolCallRecord(tool=tool, result=result, status=status)


class TestPricesFromErp:
    async def test_a_price_without_an_erp_result_is_removed(self) -> None:
        guard = PricesFromErp(PHRASE)

        decision = await guard.evaluate(
            context(text=None, reply="El precio es $25.000 y el total ARS 30.000.")
        )

        assert decision.action == "modify"
        assert decision.reason == PRICE_NOT_FROM_ERP
        assert decision.severity == "critical"
        assert decision.modified is not None
        assert "25.000" not in str(decision.modified)
        assert "30.000" not in str(decision.modified)
        assert PHRASE in str(decision.modified)

    async def test_the_same_number_from_an_erp_result_is_permitted(self) -> None:
        guard = PricesFromErp(PHRASE)

        decision = await guard.evaluate(
            context(
                text=None,
                reply="El precio es $25.000.",
                tool_calls=(erp_call(result={"product": "camioneta", "amount": "25000.00"}),),
            )
        )

        assert decision.action == "permit"
        assert decision.reason == PRICE_FROM_ERP

    async def test_a_percentage_discount_without_erp_is_removed(self) -> None:
        guard = PricesFromErp(PHRASE)

        decision = await guard.evaluate(
            context(text=None, reply="Te hago un descuento del 20% en el total.")
        )

        assert decision.action == "modify"
        assert "20%" not in str(decision.modified)
        assert PHRASE in str(decision.modified)

    async def test_a_reply_without_figures_is_permitted(self) -> None:
        guard = PricesFromErp(PHRASE)

        decision = await guard.evaluate(context(text=None, reply="Hola, ¿qué buscás?"))

        assert decision.action == "permit"
        assert decision.reason == "no_price_figures"

    async def test_a_non_erp_tool_does_not_justify_the_number(self) -> None:
        guard = PricesFromErp(PHRASE)

        decision = await guard.evaluate(
            context(
                text=None,
                reply="El precio es $25.000.",
                tool_calls=(erp_call(tool="crm_find_contact", result={"amount": "25000"}),),
            )
        )

        assert decision.action == "modify"

    async def test_a_failed_erp_call_does_not_justify_the_number(self) -> None:
        guard = PricesFromErp(PHRASE)

        decision = await guard.evaluate(
            context(
                text=None,
                reply="El precio es $25.000.",
                tool_calls=(erp_call(result={"amount": "25000"}, status=ToolStatus.ERROR),),
            )
        )

        assert decision.action == "modify"

    async def test_the_shipped_phrase_is_the_config_default(self) -> None:
        guard = PricesFromErp(GuardrailsConfig().prices_need_confirmation_phrase)

        decision = await guard.evaluate(context(text=None, reply="Total: USD 1200"))

        assert decision.action == "modify"
        assert GuardrailsConfig().prices_need_confirmation_phrase in str(decision.modified)
