"""Unit tests for ``BusinessProfile.from_markdown`` (NEGOCIO.md parsing)."""

from __future__ import annotations

from datetime import UTC, datetime, time

import pytest

from agent_kit.domain import BusinessProfile
from agent_kit.domain.business import AgentAvailability, TeamHoursBehavior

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


SCHEDULE_DOC = """---
name: Concesionaria Demo
agent_availability: outside_business_hours
team_hours_behavior: handoff
away_message: "Ahora te atiende una persona del equipo."
timezone: America/Argentina/Buenos_Aires
hours:
  lunes a viernes: "09:00 a 18:00"
  sábados: "09:00-13:00"
  domingos: "cerrado"
---

Body.
"""


def test_schedule_keys_are_parsed_into_typed_fields() -> None:
    profile = BusinessProfile.from_markdown(SCHEDULE_DOC)

    assert profile.agent_availability is AgentAvailability.OUTSIDE_BUSINESS_HOURS
    assert profile.team_hours_behavior is TeamHoursBehavior.HANDOFF
    assert profile.away_message == "Ahora te atiende una persona del equipo."
    assert profile.timezone == "America/Argentina/Buenos_Aires"
    assert profile.extra == {}


def test_schedule_keys_default_to_always_in_utc() -> None:
    profile = BusinessProfile.from_markdown(FRONT_MATTER_DOC)

    assert profile.agent_availability is AgentAvailability.ALWAYS
    assert profile.team_hours_behavior is TeamHoursBehavior.HANDOFF
    assert profile.away_message == ""
    assert profile.timezone == "UTC"


def test_the_settings_timezone_is_the_fallback() -> None:
    profile = BusinessProfile.from_markdown(FRONT_MATTER_DOC, default_timezone="Europe/Madrid")

    assert profile.timezone == "Europe/Madrid"


def test_unknown_availability_is_rejected() -> None:
    text = "---\nname: Demo\nagent_availability: sometimes\n---\nBody\n"

    with pytest.raises(ValueError, match="agent_availability"):
        BusinessProfile.from_markdown(text)


def test_unknown_team_hours_behavior_is_rejected() -> None:
    text = "---\nname: Demo\nteam_hours_behavior: ignore\n---\nBody\n"

    with pytest.raises(ValueError, match="team_hours_behavior"):
        BusinessProfile.from_markdown(text)


def test_unknown_timezone_is_rejected() -> None:
    text = "---\nname: Demo\ntimezone: Marte/Olympus\n---\nBody\n"

    with pytest.raises(ValueError, match="Marte/Olympus"):
        BusinessProfile.from_markdown(text)


def test_a_scheduled_profile_needs_parseable_hours() -> None:
    text = """---
name: Demo
agent_availability: outside_business_hours
hours:
  monday: "09:00-18:00"
---
Body
"""

    with pytest.raises(ValueError) as excinfo:
        BusinessProfile.from_markdown(text)

    assert "monday" in str(excinfo.value)


def test_a_scheduled_profile_needs_hours_at_all() -> None:
    text = "---\nname: Demo\nagent_availability: outside_business_hours\n---\nBody\n"

    with pytest.raises(ValueError, match="hours"):
        BusinessProfile.from_markdown(text)


def test_an_always_profile_never_parses_the_hours() -> None:
    text = """---
name: Demo
hours:
  weekdays: "9 to 6"
---
Body
"""

    profile = BusinessProfile.from_markdown(text)

    assert profile.agent_availability is AgentAvailability.ALWAYS
    assert profile.hours == {"weekdays": "9 to 6"}


def test_business_hours_are_parsed_with_the_profile_timezone() -> None:
    profile = BusinessProfile.from_markdown(SCHEDULE_DOC)

    hours = profile.business_hours()

    assert hours.timezone == "America/Argentina/Buenos_Aires"
    assert hours.windows[0] == (time(9, 0), time(18, 0))
    # 13:00 UTC is 10:00 in Buenos Aires: inside the window.
    assert hours.is_within(datetime(2026, 1, 15, 13, 0, tzinfo=UTC)) is True


PERSONA_DOC = """---
name: Concesionaria Demo
agent_name: Martín
agent_role: del equipo de atención de la concesionaria
handoff_phrases:
  - "Te paso con mi compañero Nicolás, que ya está al tanto de lo que charlamos."
  - "Ahora te sigue Nicolás, del equipo de ventas."
---

Body.
"""


def test_persona_keys_are_parsed_into_typed_fields() -> None:
    profile = BusinessProfile.from_markdown(PERSONA_DOC)

    assert profile.agent_name == "Martín"
    assert profile.agent_role == "del equipo de atención de la concesionaria"
    assert profile.handoff_phrases == [
        "Te paso con mi compañero Nicolás, que ya está al tanto de lo que charlamos.",
        "Ahora te sigue Nicolás, del equipo de ventas.",
    ]


def test_persona_keys_default_to_no_persona() -> None:
    profile = BusinessProfile.from_markdown(FRONT_MATTER_DOC)

    assert profile.agent_name == ""
    assert profile.agent_role == ""
    assert profile.handoff_phrases == []


def test_a_lone_agent_name_is_rejected() -> None:
    text = "---\nname: Demo\nagent_name: Martín\n---\nBody\n"

    with pytest.raises(ValueError, match="agent_role"):
        BusinessProfile.from_markdown(text)


def test_a_lone_agent_role_is_rejected() -> None:
    text = "---\nname: Demo\nagent_role: del equipo\n---\nBody\n"

    with pytest.raises(ValueError, match="agent_name"):
        BusinessProfile.from_markdown(text)


def test_handoff_phrases_accept_a_single_phrase() -> None:
    text = '---\nname: Demo\nhandoff_phrases: "Te paso con Nicolás."\n---\nBody\n'

    profile = BusinessProfile.from_markdown(text)

    assert profile.handoff_phrases == ["Te paso con Nicolás."]


def test_handoff_phrases_reject_an_empty_phrase() -> None:
    text = '---\nname: Demo\nhandoff_phrases:\n  - "Te paso con Nicolás."\n  - "  "\n---\nBody\n'

    with pytest.raises(ValueError, match="handoff_phrases"):
        BusinessProfile.from_markdown(text)


def test_handoff_phrases_reject_a_phrase_that_is_not_text() -> None:
    text = "---\nname: Demo\nhandoff_phrases:\n  - key: value\n---\nBody\n"

    with pytest.raises(ValueError, match="handoff_phrases"):
        BusinessProfile.from_markdown(text)
