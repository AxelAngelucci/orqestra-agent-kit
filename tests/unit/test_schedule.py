"""The availability schedule: Spanish business hours and the answer/handoff/silent gate."""

from __future__ import annotations

from datetime import UTC, datetime, time

import pytest

from agent_kit.agent.schedule import ScheduleDecision, decide, next_agent_window
from agent_kit.domain.business import BusinessProfile, parse_business_hours

HOURS = {
    "lunes a viernes": "09:00 a 18:00",
    "sábados": "09:00-13:00",
    "domingos": "cerrado",
}

# 2026-01-15 is a Thursday, 2026-01-17 a Saturday and 2026-01-18 a Sunday.
THURSDAY_NOON = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
THURSDAY_NIGHT = datetime(2026, 1, 15, 21, 30, tzinfo=UTC)
SATURDAY = datetime(2026, 1, 17, 12, 0, tzinfo=UTC)
SUNDAY = datetime(2026, 1, 18, 12, 0, tzinfo=UTC)


def make_business(
    *,
    availability: str = "outside_business_hours",
    behavior: str = "handoff",
    timezone: str = "UTC",
    hours: dict[str, str] | None = None,
    away_message: str = "",
) -> BusinessProfile:
    entries = dict(HOURS) if hours is None else dict(hours)
    lines = [
        "---",
        "name: Concesionaria Demo",
        f"agent_availability: {availability}",
        f"team_hours_behavior: {behavior}",
        f"timezone: {timezone}",
    ]
    if entries:
        lines.append("hours:")
        lines.extend(f'  "{day}": "{value}"' for day, value in entries.items())
    else:
        lines.append("hours: {}")
    if away_message:
        lines.append(f'away_message: "{away_message}"')
    lines.extend(["---", "", "Somos una concesionaria de autos usados.", ""])
    return BusinessProfile.from_markdown("\n".join(lines))


class TestParseBusinessHours:
    def test_day_ranges_plurals_and_closed_days_are_understood(self) -> None:
        hours = parse_business_hours(HOURS)

        assert hours.windows == {
            0: (time(9, 0), time(18, 0)),
            1: (time(9, 0), time(18, 0)),
            2: (time(9, 0), time(18, 0)),
            3: (time(9, 0), time(18, 0)),
            4: (time(9, 0), time(18, 0)),
            5: (time(9, 0), time(13, 0)),
        }
        assert hours.timezone == "UTC"

    @pytest.mark.parametrize(
        ("spec", "day"),
        [
            ("lunes", 0),
            ("lun", 0),
            ("martes", 1),
            ("mar", 1),
            ("miércoles", 2),
            ("miercoles", 2),
            ("mié", 2),
            ("mie", 2),
            ("jueves", 3),
            ("jue", 3),
            ("viernes", 4),
            ("vie", 4),
            ("sábado", 5),
            ("sabado", 5),
            ("sáb", 5),
            ("sab", 5),
            ("domingo", 6),
            ("dom", 6),
        ],
    )
    def test_day_names_and_abbreviations_are_understood(self, spec: str, day: int) -> None:
        hours = parse_business_hours({spec: "09:00 a 18:00"})

        assert hours.windows == {day: (time(9, 0), time(18, 0))}

    def test_day_range_accepts_a_dash_and_a_time_range_with_a_dash(self) -> None:
        hours = parse_business_hours({"lun-vie": "08:00-12:00"})

        assert sorted(hours.windows) == [0, 1, 2, 3, 4]
        assert hours.windows[0] == (time(8, 0), time(12, 0))

    def test_closed_entries_leave_the_day_without_a_window(self) -> None:
        hours = parse_business_hours(
            {"lunes a viernes": "09:00 a 18:00", "miércoles": "cerrado", "sábados": "cerrado"}
        )

        assert sorted(hours.windows) == [0, 1, 3, 4]

    def test_empty_mapping_opens_no_window(self) -> None:
        hours = parse_business_hours({})

        assert hours.windows == {}
        assert hours.is_within(THURSDAY_NOON) is False

    @pytest.mark.parametrize(
        ("entry", "fragment"),
        [
            ({"lunes a viernes": "de 9 a 18"}, "de 9 a 18"),
            ({"lunes": "09:00 a 25:00"}, "09:00 a 25:00"),
            ({"lunes": "abierto"}, "abierto"),
            ({"funday": "09:00 a 18:00"}, "funday"),
            ({"viernes a lunes": "09:00 a 18:00"}, "viernes a lunes"),
            ({"lunes": "18:00 a 09:00"}, "18:00 a 09:00"),
        ],
    )
    def test_unparsable_entries_raise_with_the_offending_entry(
        self, entry: dict[str, str], fragment: str
    ) -> None:
        with pytest.raises(ValueError) as excinfo:
            parse_business_hours(entry)

        assert fragment in str(excinfo.value)

    def test_describe_merges_consecutive_days(self) -> None:
        described = parse_business_hours(HOURS).describe()

        assert "lunes a viernes 09:00-18:00" in described
        assert "sábado 09:00-13:00" in described
        assert "UTC" in described


class TestIsWithin:
    def test_the_window_is_half_open_and_closed_days_never_match(self) -> None:
        hours = parse_business_hours(HOURS)

        assert hours.is_within(datetime(2026, 1, 15, 8, 59, tzinfo=UTC)) is False
        assert hours.is_within(datetime(2026, 1, 15, 9, 0, tzinfo=UTC)) is True
        assert hours.is_within(datetime(2026, 1, 15, 17, 59, tzinfo=UTC)) is True
        assert hours.is_within(datetime(2026, 1, 15, 18, 0, tzinfo=UTC)) is False
        assert hours.is_within(SATURDAY) is True
        assert hours.is_within(SUNDAY) is False

    def test_the_instant_is_converted_to_the_profile_timezone(self) -> None:
        hours = parse_business_hours(HOURS, timezone="America/Argentina/Buenos_Aires")

        # 11:00 UTC is 08:00 in Buenos Aires: the window has not opened yet.
        assert hours.is_within(datetime(2026, 1, 15, 11, 0, tzinfo=UTC)) is False
        # 12:00 UTC is 09:00 local: the window just opened.
        assert hours.is_within(datetime(2026, 1, 15, 12, 0, tzinfo=UTC)) is True
        # 21:00 UTC is 18:00 local: the window just closed.
        assert hours.is_within(datetime(2026, 1, 15, 21, 0, tzinfo=UTC)) is False

    def test_a_naive_datetime_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="timezone-aware"):
            parse_business_hours(HOURS).is_within(datetime(2026, 1, 15, 12, 0))


class TestDecide:
    def test_always_answers_whenever(self) -> None:
        business = make_business(availability="always")

        assert decide(business, THURSDAY_NOON) == ScheduleDecision("answer", "always")
        assert decide(business, SUNDAY) == ScheduleDecision("answer", "always")

    def test_outside_business_hours_hands_off_while_the_team_is_on(self) -> None:
        decision = decide(make_business(), THURSDAY_NOON)

        assert decision.action == "handoff"
        assert decision.reason == "team_window"

    def test_outside_business_hours_answers_when_the_team_is_off(self) -> None:
        business = make_business()

        assert decide(business, THURSDAY_NIGHT) == ScheduleDecision("answer", "agent_window")
        assert decide(business, SUNDAY) == ScheduleDecision("answer", "agent_window")

    def test_business_hours_answers_inside_the_window_only(self) -> None:
        business = make_business(availability="business_hours")

        assert decide(business, THURSDAY_NOON) == ScheduleDecision("answer", "agent_window")
        assert decide(business, THURSDAY_NIGHT).action == "handoff"
        assert decide(business, SUNDAY).action == "handoff"

    @pytest.mark.parametrize(
        ("availability", "moment"),
        [("outside_business_hours", THURSDAY_NOON), ("business_hours", THURSDAY_NIGHT)],
    )
    def test_silent_behavior_replaces_the_handoff(
        self, availability: str, moment: datetime
    ) -> None:
        business = make_business(availability=availability, behavior="silent")

        assert decide(business, moment) == ScheduleDecision("silent", "team_window")

    def test_the_injected_clock_wins_over_the_passed_instant(self) -> None:
        decision = decide(make_business(), THURSDAY_NIGHT, clock=lambda: THURSDAY_NOON)

        assert decision.action == "handoff"


class TestNextAgentWindow:
    def test_outside_business_hours_mode_opens_when_the_team_closes(self) -> None:
        target = next_agent_window(make_business(), THURSDAY_NOON)

        assert target == datetime(2026, 1, 15, 18, 0, tzinfo=UTC)

    def test_business_hours_mode_opens_at_the_next_window_start(self) -> None:
        target = next_agent_window(make_business(availability="business_hours"), THURSDAY_NIGHT)

        assert target == datetime(2026, 1, 16, 9, 0, tzinfo=UTC)

    def test_the_next_window_skips_a_closed_weekend(self) -> None:
        business = make_business(
            availability="business_hours", timezone="America/Argentina/Buenos_Aires"
        )

        # Saturday 12:00 local: the agent does not work again until Monday 09:00 local.
        target = next_agent_window(business, SATURDAY)

        assert target == datetime(2026, 1, 19, 12, 0, tzinfo=UTC)
