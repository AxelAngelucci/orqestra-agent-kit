"""Tests for the ``none`` ERP adapter: a deployment that has no ERP at all.

``NoERP`` is wired when the business keeps stock, prices and balances nowhere or only
in a person's head. It never answers with invented data: every port method refuses with
a clear message, and the tools registry leaves the ERP tools out (``test_tools``).
"""

from __future__ import annotations

import pytest

from agent_kit.adapters.erp.none import NoERP
from agent_kit.domain import QuoteDraft
from agent_kit.ports import ERP

DRAFT = QuoteDraft(product="sedan", quantity=1, customer_id="cust-1", notes="no erp")


def test_no_erp_satisfies_the_erp_port() -> None:
    assert isinstance(NoERP(), ERP)


@pytest.mark.parametrize(
    ("call", "argument"),
    [
        ("stock", "sedan"),
        ("price", "sedan"),
        ("order_status", "order-1"),
        ("balance", "cust-1"),
    ],
)
async def test_no_erp_refuses_every_read(call: str, argument: str) -> None:
    erp = NoERP()

    with pytest.raises(LookupError, match="ERP no configurado") as error:
        await getattr(erp, call)(argument)

    assert call in str(error.value), "the message names the operation that refused"


@pytest.mark.parametrize("call", ["create_quote", "create_order"])
async def test_no_erp_refuses_every_write(call: str) -> None:
    erp = NoERP()

    with pytest.raises(LookupError, match="ERP no configurado") as error:
        await getattr(erp, call)(DRAFT)

    assert call in str(error.value)
