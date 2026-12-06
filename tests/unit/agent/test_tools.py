"""Native tools: schemas, results and the registry that dispatches them."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from tests.unit.agent.support import make_ports, ref

from agent_kit.agent.tools import (
    NATIVE_TOOL_NAMES,
    ToolContext,
    ToolError,
    ToolRegistry,
    build_tool_registry,
)

START = datetime(2026, 1, 16, 9, 0, tzinfo=UTC)
END = datetime(2026, 1, 16, 12, 0, tzinfo=UTC)


@pytest.fixture
def registry() -> ToolRegistry:
    return build_tool_registry(make_ports())


def test_every_documented_tool_is_registered(registry: ToolRegistry) -> None:
    expected = {
        "crm_find_contact",
        "crm_upsert_contact",
        "crm_set_stage",
        "crm_add_note",
        "crm_set_next_step",
        "erp_stock",
        "erp_price",
        "erp_order_status",
        "erp_balance",
        "erp_create_quote",
        "erp_create_order",
        "calendar_free_slots",
        "calendar_reserve",
        "calendar_reschedule",
        "calendar_cancel",
        "kb_search",
        "inbox_add_private_note",
        "inbox_add_labels",
    }

    assert set(NATIVE_TOOL_NAMES) == expected
    assert set(registry.names()) == expected


def test_every_native_tool_has_a_pydantic_args_schema(registry: ToolRegistry) -> None:
    for name in registry.names():
        spec = registry.get(name)
        assert spec is not None
        assert spec.args_schema is not None, name
        assert spec.result_keys, name


def test_registry_describes_tools_for_the_prompt(registry: ToolRegistry) -> None:
    descriptions = registry.describe()

    assert set(descriptions) == set(registry.names())
    assert "product" in descriptions["erp_stock"]


async def test_crm_find_contact_returns_the_contact_as_a_dict(registry: ToolRegistry) -> None:
    await registry.run("crm_upsert_contact", {"name": "Ana", "phone": "+5491100000000"})

    result = await registry.run("crm_find_contact", {"phone_or_email": "+5491100000000"})

    assert result["found"] is True
    assert result["contact"]["name"] == "Ana"
    assert result["contact"]["id"] == "contact-1"


async def test_crm_find_contact_reports_a_miss(registry: ToolRegistry) -> None:
    result = await registry.run("crm_find_contact", {"phone_or_email": "+5491100000001"})

    assert result == {"found": False, "contact": None}


async def test_erp_stock_serialises_the_stock_level() -> None:
    registry = build_tool_registry(make_ports())

    result = await registry.run("erp_stock", {"product": "camioneta"})

    assert result == {"product": "camioneta", "quantity": 2, "available": True}


async def test_erp_price_serialises_money_as_text() -> None:
    registry = build_tool_registry(make_ports())

    result = await registry.run("erp_price", {"product": "sedan"})

    assert result["product"] == "sedan"
    assert result["amount"] == "15000.00"
    assert result["currency"] == "USD"


async def test_erp_create_quote_records_the_quote_in_the_erp() -> None:
    ports = make_ports()
    registry = build_tool_registry(ports)

    result = await registry.run(
        "erp_create_quote",
        {"product": "sedan", "quantity": 1, "customer_id": "contact-1", "total": 15000},
    )

    assert result["quote_id"] == "quote-1"
    assert result["status"] == "draft"
    assert len(ports.erp.quotes) == 1


async def test_calendar_free_slots_returns_slot_dicts() -> None:
    registry = build_tool_registry(make_ports())

    result = await registry.run(
        "calendar_free_slots",
        {"service": "test-drive", "start": START.isoformat(), "end": END.isoformat()},
    )

    assert result["service"] == "test-drive"
    assert len(result["slots"]) == 3
    assert result["slots"][0]["start"] == START.isoformat()


async def test_calendar_reserve_books_the_slot_and_names_the_contact() -> None:
    ports = make_ports()
    registry = build_tool_registry(ports)

    result = await registry.run(
        "calendar_reserve",
        {
            "service": "test-drive",
            "start": START.isoformat(),
            "end": (START + timedelta(hours=1)).isoformat(),
            "contact_name": "Ana",
            "contact_phone": "+5491100000000",
            "contact_id": "contact-1",
        },
    )

    assert result["booking_id"] == "booking-1"
    assert result["contact_id"] == "contact-1"
    assert len(ports.calendar.bookings) == 1


async def test_calendar_reserve_requires_a_way_to_reach_the_customer() -> None:
    registry = build_tool_registry(make_ports())

    with pytest.raises(ToolError, match="contact_phone or contact_email"):
        await registry.run(
            "calendar_reserve",
            {
                "service": "test-drive",
                "start": START.isoformat(),
                "end": (START + timedelta(hours=1)).isoformat(),
            },
        )


async def test_calendar_cancel_marks_the_booking() -> None:
    ports = make_ports()
    registry = build_tool_registry(ports)
    booked = await registry.run(
        "calendar_reserve",
        {
            "service": "test-drive",
            "start": START.isoformat(),
            "end": (START + timedelta(hours=1)).isoformat(),
            "contact_phone": "+5491100000000",
        },
    )

    result = await registry.run("calendar_cancel", {"booking_id": booked["booking_id"]})

    assert result["cancelled"] is True
    assert ports.calendar.bookings[booked["booking_id"]].status.value == "cancelled"


async def test_kb_search_returns_snippets(registry: ToolRegistry) -> None:
    result = await registry.run("kb_search", {"query": "garantia"})

    assert result["snippets"][0]["text"] == "La garantia es de 3 anos."


async def test_inbox_tools_need_the_conversation_context() -> None:
    ports = make_ports()
    registry = build_tool_registry(ports)

    with pytest.raises(ToolError, match="conversation"):
        await registry.run("inbox_add_private_note", {"text": "hola"})

    with pytest.raises(ToolError, match="no inbox configured"):
        await registry.run(
            "inbox_add_private_note",
            {"text": "hola"},
            context=ToolContext(conversation=ref()),
        )


async def test_inbox_tools_use_the_wired_inbox() -> None:
    from tests.contract.support import MemoryInbox

    inbox = MemoryInbox()
    ports = make_ports(inbox=inbox)
    registry = build_tool_registry(ports)

    await registry.run(
        "inbox_add_labels",
        {"labels": ["lead", "camioneta"]},
        context=ToolContext(conversation=ref()),
    )

    assert inbox.labels[ref().key] == ["lead", "camioneta"]


async def test_unknown_tool_raises_lookup_error(registry: ToolRegistry) -> None:
    with pytest.raises(LookupError, match="shell_exec"):
        await registry.run("shell_exec", {})


async def test_invalid_arguments_raise_a_tool_error(registry: ToolRegistry) -> None:
    with pytest.raises(ToolError, match="product"):
        await registry.run("erp_stock", {})


async def test_unknown_product_becomes_a_tool_error(registry: ToolRegistry) -> None:
    with pytest.raises(ToolError, match="unknown product"):
        await registry.run("erp_stock", {"product": "tractor"})


def test_validate_reports_the_missing_field(registry: ToolRegistry) -> None:
    spec = registry.get("erp_price")
    assert spec is not None

    message = spec.validate({})

    assert message is not None
    assert "product" in message


def test_validate_result_checks_the_declared_keys(registry: ToolRegistry) -> None:
    spec = registry.get("erp_stock")
    assert spec is not None

    assert spec.validate_result(None) == "erp_stock returned no result"
    assert spec.validate_result({"product": "sedan"}) == "erp_stock result is missing quantity"
    assert spec.validate_result({"product": "sedan", "quantity": 2}) is None


def test_quote_schema_rejects_a_non_positive_quantity(registry: ToolRegistry) -> None:
    spec = registry.get("erp_create_quote")
    assert spec is not None

    assert spec.validate({"product": "sedan", "quantity": 1, "customer_id": "c1"}) is None
    problem = spec.validate({"product": "sedan", "quantity": 0, "customer_id": "c1"})

    assert problem is not None
    assert "quantity" in problem
