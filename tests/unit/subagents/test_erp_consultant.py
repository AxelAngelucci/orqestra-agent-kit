"""The ERP consultant subagent: answers that always name their data source."""

from __future__ import annotations

from decimal import Decimal

import pytest
from tests.contract.support import MemoryERP

from agent_kit.agent.prompts import PromptLibrary
from agent_kit.subagents.erp_consultant import ERPConsultant


@pytest.fixture
def consultant() -> ERPConsultant:
    return ERPConsultant(
        MemoryERP(
            stock_levels={"camioneta": 2},
            prices={"camioneta": Decimal("25000.00")},
            orders={"order-1": "shipped"},
            balances={"cust-1": Decimal("500.00")},
        )
    )


async def test_stock_answer_names_the_erp(consultant: ERPConsultant) -> None:
    answer = await consultant.stock("camioneta")

    assert answer.data_source == "erp.stock"
    assert "2" in answer.text
    assert answer.data["quantity"] == 2


async def test_price_answer_formats_the_amount(consultant: ERPConsultant) -> None:
    answer = await consultant.price("camioneta")

    assert answer.data_source == "erp.price"
    assert "25000.00" in answer.text
    assert answer.data["currency"] == "USD"


async def test_order_status_answer(consultant: ERPConsultant) -> None:
    answer = await consultant.order_status("order-1")

    assert answer.data_source == "erp.order_status"
    assert "shipped" in answer.text


async def test_balance_answer(consultant: ERPConsultant) -> None:
    answer = await consultant.balance("cust-1")

    assert answer.data_source == "erp.balance"
    assert "500.00" in answer.text


async def test_out_of_stock_is_reported_as_such() -> None:
    consultant = ERPConsultant(MemoryERP(stock_levels={"camioneta": 0}))

    answer = await consultant.stock("camioneta")

    assert answer.data["available"] is False
    assert "sin stock" in answer.text.lower()


async def test_unknown_product_propagates_the_port_error(consultant: ERPConsultant) -> None:
    with pytest.raises(LookupError, match="unknown product"):
        await consultant.stock("tractor")


async def test_the_answer_block_comes_from_the_prompt_folder(consultant: ERPConsultant) -> None:
    consultant = ERPConsultant(consultant._erp, prompts=PromptLibrary.load("prompts"))

    answer = await consultant.stock("camioneta")

    assert "Fuente: erp.stock" in answer.text
    assert "No inventes stock, precios, estados de pedido ni saldos." in answer.text
