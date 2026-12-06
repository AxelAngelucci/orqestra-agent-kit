"""Tests for the in-memory CRM adapter (default adapter, no credentials)."""

from __future__ import annotations

import pytest
from tests.contract import suite as conformance

from agent_kit.adapters.crm.memory import MemoryCRM
from agent_kit.domain import Contact
from agent_kit.ports import CRM


def test_memory_crm_satisfies_the_crm_port() -> None:
    assert isinstance(MemoryCRM(), CRM)


async def test_memory_crm_conformance() -> None:
    await conformance.check_crm(MemoryCRM())


async def test_memory_crm_keeps_notes_in_order_and_the_last_next_step() -> None:
    crm = MemoryCRM()
    created = await crm.upsert_contact(conformance.make_contact())

    await crm.add_note(created.id or "", "Called about the SUV.")
    await crm.add_note(created.id or "", "Sent the brochure.")

    assert crm.notes[created.id or ""] == ["Called about the SUV.", "Sent the brochure."]

    await crm.set_next_step(created.id or "", "call back", conformance.NOW)
    await crm.set_next_step(created.id or "", "send brochure")

    step, due = crm.next_steps[created.id or ""]
    assert step == "send brochure", "the latest next step wins"
    assert due is None


async def test_memory_crm_lookup_is_case_and_whitespace_insensitive() -> None:
    crm = MemoryCRM()
    created = await crm.upsert_contact(conformance.make_contact())

    assert (await crm.find_contact("  ADA@EXAMPLE.COM ")) == created
    assert (await crm.find_contact("+15550001111")) == created
    assert await crm.find_contact("nobody@example.com") is None


async def test_memory_crm_assigns_unique_ids_and_preserves_the_pipeline_stage() -> None:
    crm = MemoryCRM()
    first = await crm.upsert_contact(conformance.make_contact())
    second = await crm.upsert_contact(
        Contact(name="Grace Hopper", phone="+15550002222", email="grace@example.com")
    )

    assert first.id != second.id
    await crm.set_stage(first.id or "", "qualified")

    updated = await crm.upsert_contact(
        Contact(name="Ada Byron", id=first.id, phone="+15550001111", email="ada@example.com")
    )

    assert updated.stage == "qualified", "upsert must not reset the pipeline stage"
    assert updated.name == "Ada Byron"


@pytest.mark.parametrize("method", ["set_stage", "add_note", "set_next_step"])
async def test_memory_crm_rejects_unknown_contact_ids(method: str) -> None:
    crm = MemoryCRM()

    with pytest.raises(LookupError):
        if method == "set_stage":
            await crm.set_stage("unknown", "qualified")
        elif method == "add_note":
            await crm.add_note("unknown", "note")
        else:
            await crm.set_next_step("unknown", "call back")
