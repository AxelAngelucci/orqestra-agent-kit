"""Unit tests for ``BusinessProfile.from_markdown`` (NEGOCIO.md parsing)."""

from __future__ import annotations

import pytest

from agent_kit.domain import BusinessProfile

FRONT_MATTER_DOC = """---
name: Concesionaria Demo
hours:
  monday: "09:00-18:00"
  saturday: "09:00-13:00"
services:
  - test drive
  - financing
policies:
  - no returns after 7 days
tone: friendly and concise
what_it_may_promise:
  - schedule a test drive
what_it_escalates:
  - discount requests above 5%
city: Rosario
---

# Concesionaria Demo

Horario de atencion y preguntas frecuentes.
"""


def test_front_matter_is_parsed_into_typed_fields() -> None:
    profile = BusinessProfile.from_markdown(FRONT_MATTER_DOC)

    assert profile.name == "Concesionaria Demo"
    assert profile.hours == {"monday": "09:00-18:00", "saturday": "09:00-13:00"}
    assert profile.services == ["test drive", "financing"]
    assert profile.policies == ["no returns after 7 days"]
    assert profile.tone == "friendly and concise"
    assert profile.what_it_may_promise == ["schedule a test drive"]
    assert profile.what_it_escalates == ["discount requests above 5%"]


def test_unknown_front_matter_keys_are_kept_in_extra() -> None:
    profile = BusinessProfile.from_markdown(FRONT_MATTER_DOC)

    assert profile.extra == {"city": "Rosario"}


def test_raw_markdown_and_body_are_preserved_for_prompts() -> None:
    profile = BusinessProfile.from_markdown(FRONT_MATTER_DOC)

    assert profile.raw_markdown == FRONT_MATTER_DOC
    assert profile.body.strip().startswith("# Concesionaria Demo")
    assert "city: Rosario" not in profile.body


def test_markdown_without_front_matter_keeps_the_whole_text() -> None:
    text = "# Negocio\n\nAtendemos de lunes a viernes.\n"

    profile = BusinessProfile.from_markdown(text)

    assert profile.name == ""
    assert profile.hours == {}
    assert profile.services == []
    assert profile.policies == []
    assert profile.what_it_may_promise == []
    assert profile.what_it_escalates == []
    assert profile.extra == {}
    assert profile.raw_markdown == text
    assert profile.body == text


def test_scalar_values_are_normalised_to_lists() -> None:
    text = """---
name: Taller Demo
services: oil change
policies: "payment up front"
what_it_may_promise: quote an appointment
what_it_escalates: refunds
hours: 09:00-18:00
---
Body.
"""

    profile = BusinessProfile.from_markdown(text)

    assert profile.services == ["oil change"]
    assert profile.policies == ["payment up front"]
    assert profile.what_it_may_promise == ["quote an appointment"]
    assert profile.what_it_escalates == ["refunds"]
    assert profile.hours == {"default": "09:00-18:00"}


def test_mapping_values_are_flattened_to_readable_lines() -> None:
    text = """---
name: Taller Demo
services:
  oil: "oil change"
  brakes: "brake service"
---
"""

    profile = BusinessProfile.from_markdown(text)

    assert profile.services == ["oil: oil change", "brakes: brake service"]


def test_malformed_front_matter_raises_a_clear_error() -> None:
    text = "---\nname: [unclosed\n---\nBody\n"

    with pytest.raises(ValueError, match="YAML"):
        BusinessProfile.from_markdown(text)


def test_front_matter_must_be_a_mapping() -> None:
    text = "---\n- just\n- a list\n---\nBody\n"

    with pytest.raises(ValueError, match="mapping"):
        BusinessProfile.from_markdown(text)


def test_empty_document_parses_to_an_empty_profile() -> None:
    profile = BusinessProfile.from_markdown("")

    assert profile.name == ""
    assert profile.raw_markdown == ""


def test_profile_is_frozen() -> None:
    profile = BusinessProfile.from_markdown(FRONT_MATTER_DOC)

    with pytest.raises(AttributeError):
        profile.name = "other"  # type: ignore[misc]
