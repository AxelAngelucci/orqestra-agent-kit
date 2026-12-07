"""Business profile loaded from ``config/NEGOCIO.md``.

The file is the business equivalent of ``CLAUDE.md``: markdown prose plus an
optional YAML front matter with the machine-readable facts the agent must respect.
The raw text is kept verbatim because it is injected into prompts.

The front matter also declares *when* the agent is allowed to answer
(``agent_availability``), what happens to a message that arrives while the team is
on (``team_hours_behavior``), the text the customer gets in that case
(``away_message``) and the time zone the ``hours`` mapping is written in
(``timezone``). ``hours`` is free-form in the file and parsed by
:func:`parse_business_hours`.

The persona the customer talks to is declared here too: ``agent_name`` and
``agent_role`` (the name and the team the agent speaks for) and ``handoff_phrases``
(the natural ways the agent announces it is passing the conversation to a person).
Those keys carry no identity policy: the honesty rule lives in ``prompts/sistema.md``
and is fixed — when a customer asks whether it is a bot, the agent says it is the
team's digital assistant and offers a person. Nothing in this file, and no other
configuration, can make the agent deny being an AI.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from enum import StrEnum
from typing import Any
from zoneinfo import ZoneInfo

import yaml

_FRONT_MATTER = re.compile(
    r"\A---[ \t]*\r?\n(?P<metadata>.*?)\r?\n---[ \t]*(?:\r?\n|\Z)",
    re.DOTALL,
)

_KNOWN_KEYS = frozenset(
    {
        "name",
        "agent_name",
        "agent_role",
        "handoff_phrases",
        "hours",
        "services",
        "policies",
        "tone",
        "what_it_may_promise",
        "what_it_escalates",
        "agent_availability",
        "team_hours_behavior",
        "away_message",
        "timezone",
    }
)

#: Day names as a business owner writes them, Monday first.
_DAY_NAMES = (
    "lunes",
    "martes",
    "miércoles",
    "jueves",
    "viernes",
    "sábado",
    "domingo",
)

#: Values that mean "the team does not work that day".
_CLOSED_VALUES = frozenset({"cerrado", "cerrada", "closed", "no atiende", "sin atencion"})

#: ``09:00 a 18:00``, ``09:00-18:00``, ``9:00 hasta 18:00``.
_TIME_RANGE = re.compile(
    r"^\s*(?P<start>\d{1,2}[:.]\d{2})\s*(?:a|hasta|-|–)\s*(?P<end>\d{1,2}[:.]\d{2})\s*$"
)

#: ``lunes a viernes``, ``lun-vie`` (the ``a`` needs spaces so ``sábados`` stays whole).
_DAY_RANGE = re.compile(r"\s+(?:a|hasta)\s+|\s*[-–]\s*")

#: Minimum characters of a day name so ``lun`` matches but a typo does not.
_MIN_DAY_CHARS = 3


class AgentAvailability(StrEnum):
    """When the agent is allowed to answer at all."""

    ALWAYS = "always"
    OUTSIDE_BUSINESS_HOURS = "outside_business_hours"
    BUSINESS_HOURS = "business_hours"


class TeamHoursBehavior(StrEnum):
    """What happens to an inbound message while the agent is off."""

    HANDOFF = "handoff"
    SILENT = "silent"


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    return str(value).strip()


def _list_items(value: Any) -> list[str]:
    if isinstance(value, dict):
        return [f"{key}: {_as_text(item)}" for key, item in value.items()]
    if isinstance(value, str):
        return [line.strip() for line in value.splitlines() if line.strip()]
    if isinstance(value, (list, tuple)):
        items: list[str] = []
        for item in value:
            items.extend(_list_items(item))
        return items
    text = _as_text(value)
    return [text] if text else []


def _as_list(value: Any) -> list[str]:
    return _list_items(value)


def _as_hours(value: Any) -> dict[str, str]:
    if isinstance(value, dict):
        return {str(key): text for key, item in value.items() if (text := _as_text(item))}
    if isinstance(value, str):
        text = value.strip()
        return {"default": text} if text else {}
    if isinstance(value, (list, tuple)):
        text = ", ".join(_list_items(value))
        return {"default": text} if text else {}
    text = _as_text(value)
    return {"default": text} if text else {}


def _as_phrase_list(value: Any) -> list[str]:
    """Parse ``handoff_phrases``: hand-written one-line variants, never empty.

    Raises:
        ValueError: when a variant is not text or is blank, so a typo fails at load
            time instead of leaving the handoff without words.
    """
    if value is None:
        return []
    items: Any = value.splitlines() if isinstance(value, str) else value
    if not isinstance(items, (list, tuple)):
        raise ValueError(f"handoff_phrases must be a list of phrases: {value!r}")
    phrases: list[str] = []
    for item in items:
        if not isinstance(item, str):
            raise ValueError(
                f"handoff_phrases must be a list of phrases (text): {type(item).__name__} found"
            )
        text = item.strip()
        if not text:
            raise ValueError("handoff_phrases has an empty phrase")
        phrases.append(text)
    return phrases


def _persona(name: Any, role: Any) -> tuple[str, str]:
    """The agent name and role, which only make sense together.

    Raises:
        ValueError: when one of the two keys is declared without the other; the
            message names the missing key, so the owner fixes it instead of
            shipping an identity line that reads ``Sos , .``.
    """
    agent_name = _as_text(name)
    agent_role = _as_text(role)
    if bool(agent_name) != bool(agent_role):
        missing = "agent_role" if agent_name else "agent_name"
        raise ValueError(f"agent_name and agent_role go together: set `{missing}` as well")
    return agent_name, agent_role


def _as_availability(value: Any) -> AgentAvailability:
    text = _as_text(value).casefold()
    if not text:
        return AgentAvailability.ALWAYS
    try:
        return AgentAvailability(text)
    except ValueError as exc:
        allowed = ", ".join(item.value for item in AgentAvailability)
        raise ValueError(f"agent_availability must be one of {allowed}: {text!r}") from exc


def _as_team_hours_behavior(value: Any) -> TeamHoursBehavior:
    text = _as_text(value).casefold()
    if not text:
        return TeamHoursBehavior.HANDOFF
    try:
        return TeamHoursBehavior(text)
    except ValueError as exc:
        allowed = ", ".join(item.value for item in TeamHoursBehavior)
        raise ValueError(f"team_hours_behavior must be one of {allowed}: {text!r}") from exc


def _zone(name: str) -> ZoneInfo:
    """Resolve an IANA time zone name.

    Raises:
        ValueError: when ``name`` is not a zone known to ``zoneinfo``.
    """
    try:
        return ZoneInfo(name)
    except (KeyError, ValueError) as exc:
        raise ValueError(f"unknown timezone: {name!r}") from exc


def _fold(text: str) -> str:
    """Lowercase ``text`` and strip accents, so ``miércoles`` matches ``miercoles``."""
    decomposed = unicodedata.normalize("NFKD", text)
    folded = "".join(char for char in decomposed if not unicodedata.combining(char))
    return folded.casefold().strip()


def _clock_time(raw: str) -> time:
    hours, _, minutes = raw.replace(".", ":").partition(":")
    return time(int(hours), int(minutes))


def _day_index(token: str) -> int:
    candidate = _fold(token).rstrip(".")
    forms = [candidate]
    if candidate.endswith("s"):
        forms.append(candidate[:-1])
    for form in forms:
        if len(form) < _MIN_DAY_CHARS:
            continue
        for index, name in enumerate(_DAY_NAMES):
            if _fold(name).startswith(form):
                return index
    raise ValueError(f"unknown day {token.strip()!r} (use lunes…domingo)")


def _parse_days(spec: str) -> list[int]:
    parts = [part for part in _DAY_RANGE.split(_fold(spec)) if part.strip()]
    if not parts:
        raise ValueError("empty day specification")
    if len(parts) == 1:
        return [_day_index(parts[0])]
    if len(parts) != 2:
        raise ValueError("a day range takes two days ('lunes a viernes')")
    first, last = _day_index(parts[0]), _day_index(parts[1])
    if last <= first:
        raise ValueError("the day range must go forward ('lunes a viernes')")
    return list(range(first, last + 1))


def _parse_entry(day_spec: str, value: str) -> tuple[list[int], time | None, time | None]:
    """Parse one ``hours`` entry into its days and its window (``None`` when closed)."""
    try:
        days = _parse_days(day_spec)
    except ValueError as exc:
        raise ValueError(f"business hours entry {day_spec!r}: {exc}") from exc

    if _fold(value) in _CLOSED_VALUES:
        return days, None, None

    match = _TIME_RANGE.match(value)
    if match is None:
        raise ValueError(
            f"business hours entry {day_spec!r}: '{value}' is not a time range "
            "('09:00 a 18:00' or '09:00-18:00') or 'cerrado'"
        )
    try:
        opens = _clock_time(match.group("start"))
        closes = _clock_time(match.group("end"))
    except ValueError as exc:
        raise ValueError(f"business hours entry {day_spec!r}: invalid time in '{value}'") from exc
    if opens >= closes:
        raise ValueError(f"business hours entry {day_spec!r}: '{value}' must close after it opens")
    return days, opens, closes


def _days_label(days: Sequence[int]) -> str:
    if len(days) == 1:
        return _DAY_NAMES[days[0]]
    if list(days) == list(range(days[0], days[-1] + 1)):
        return f"{_DAY_NAMES[days[0]]} a {_DAY_NAMES[days[-1]]}"
    return ", ".join(_DAY_NAMES[day] for day in days)


@dataclass(frozen=True, slots=True)
class BusinessHours:
    """Weekly opening windows of the team, in the profile time zone."""

    windows: dict[int, tuple[time, time]] = field(default_factory=dict)
    timezone: str = "UTC"

    def is_within(self, dt: datetime) -> bool:
        """Whether ``dt`` falls inside an opening window.

        The window is half-open: it starts when it opens and ends when it closes.

        Raises:
            ValueError: when ``dt`` is naive (no time zone to convert from).
        """
        local = self._local(dt)
        window = self.windows.get(local.weekday())
        if window is None:
            return False
        opens, closes = window
        return opens <= local.time() < closes

    def describe(self) -> str:
        """Human-readable windows, e.g. ``lunes a viernes 09:00-18:00 (UTC)``."""
        if not self.windows:
            return f"sin horario definido ({self.timezone})"
        groups: list[tuple[list[int], tuple[time, time]]] = []
        for day in sorted(self.windows):
            window = self.windows[day]
            if groups and groups[-1][1] == window and groups[-1][0][-1] == day - 1:
                groups[-1][0].append(day)
            else:
                groups.append(([day], window))
        parts = [
            f"{_days_label(days)} {opens:%H:%M}-{closes:%H:%M}" for days, (opens, closes) in groups
        ]
        return f"{'; '.join(parts)} ({self.timezone})"

    def opening_of(self, day: date) -> datetime | None:
        """When the window of ``day`` opens, or ``None`` when the team is off."""
        window = self.windows.get(day.weekday())
        if window is None:
            return None
        return datetime.combine(day, window[0], tzinfo=self._tz())

    def next_opening(self, after: datetime) -> datetime:
        """The next instant a window opens, strictly after ``after``."""
        local = self._local(after)
        for offset in range(8):
            opens = self.opening_of(local.date() + timedelta(days=offset))
            if opens is not None and opens > local:
                return opens
        raise ValueError(f"no business hours opening in the next week ({self.describe()})")

    def next_closing(self, after: datetime) -> datetime:
        """The next instant the current (or next) window closes, strictly after ``after``."""
        local = self._local(after)
        for offset in range(8):
            day = local.date() + timedelta(days=offset)
            window = self.windows.get(day.weekday())
            if window is None:
                continue
            closes = datetime.combine(day, window[1], tzinfo=self._tz())
            if closes > local:
                return closes
        raise ValueError(f"no business hours closing in the next week ({self.describe()})")

    def _tz(self) -> ZoneInfo:
        return _zone(self.timezone)

    def _local(self, dt: datetime) -> datetime:
        if dt.tzinfo is None or dt.tzinfo.utcoffset(dt) is None:
            raise ValueError("business hours need a timezone-aware datetime")
        return dt.astimezone(self._tz())


def parse_business_hours(hours: Mapping[str, str], *, timezone: str = "UTC") -> BusinessHours:
    """Parse the free-form ``hours`` mapping of ``NEGOCIO.md``.

    Keys are days or day ranges as a business owner writes them (``lunes a
    viernes``, ``sábados``, ``lun-vie``) and values are time ranges (``09:00 a
    18:00`` or ``09:00-18:00``) or ``cerrado``.

    Raises:
        ValueError: when an entry cannot be parsed or the time zone is unknown; the
            message names the offending entry.
    """
    zone = _zone(timezone)
    windows: dict[int, tuple[time, time]] = {}
    for day_spec, value in hours.items():
        days, opens, closes = _parse_entry(str(day_spec), _as_text(value))
        for day in days:
            if opens is None or closes is None:
                windows.pop(day, None)
            else:
                windows[day] = (opens, closes)
    return BusinessHours(windows=windows, timezone=zone.key)


def _split_front_matter(text: str) -> tuple[dict[str, Any], str]:
    """Split ``text`` into YAML metadata and markdown body."""
    if not text.startswith("---"):
        return {}, text

    match = _FRONT_MATTER.match(text)
    if match is None:
        return {}, text

    try:
        metadata = yaml.safe_load(match.group("metadata"))
    except yaml.YAMLError as exc:
        raise ValueError(f"invalid YAML front matter: {exc}") from exc

    if metadata is None:
        metadata = {}
    if not isinstance(metadata, dict):
        raise ValueError("front matter must be a mapping of keys to values")

    return metadata, text[match.end() :]


def _check_schedule(
    hours: Mapping[str, str], availability: AgentAvailability, timezone: str
) -> None:
    """Fail fast when the agent is scheduled but the file has no usable hours.

    Raises:
        ValueError: when the hours mapping is missing, empty or unparsable.
    """
    if availability is AgentAvailability.ALWAYS:
        return
    if not hours:
        raise ValueError(
            f"agent_availability={availability.value} requires an `hours` mapping in NEGOCIO.md"
        )
    parsed = parse_business_hours(hours, timezone=timezone)
    if not parsed.windows:
        raise ValueError(
            f"agent_availability={availability.value} needs at least one open day in `hours`"
        )


@dataclass(frozen=True, slots=True)
class BusinessProfile:
    """What the agent knows about the business it represents."""

    name: str = ""
    agent_name: str = ""
    agent_role: str = ""
    handoff_phrases: list[str] = field(default_factory=list)
    hours: dict[str, str] = field(default_factory=dict)
    services: list[str] = field(default_factory=list)
    policies: list[str] = field(default_factory=list)
    tone: str = ""
    what_it_may_promise: list[str] = field(default_factory=list)
    what_it_escalates: list[str] = field(default_factory=list)
    agent_availability: AgentAvailability = AgentAvailability.ALWAYS
    team_hours_behavior: TeamHoursBehavior = TeamHoursBehavior.HANDOFF
    away_message: str = ""
    timezone: str = "UTC"
    raw_markdown: str = ""
    body: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_markdown(cls, text: str, *, default_timezone: str = "UTC") -> BusinessProfile:
        """Parse ``NEGOCIO.md`` content.

        ``default_timezone`` is used when the front matter has no ``timezone`` key
        (the deployment passes ``settings.business_timezone``).

        Raises:
            ValueError: when the optional YAML front matter is malformed or is not
                a mapping, when a persona key is declared alone, when a handoff
                phrase is empty or is not text, when a schedule value is unknown, or
                when the agent is scheduled but ``hours`` is missing or unparsable.
        """
        metadata, body = _split_front_matter(text)
        known = {key: metadata[key] for key in _KNOWN_KEYS if key in metadata}
        extra = {key: value for key, value in metadata.items() if key not in _KNOWN_KEYS}

        agent_name, agent_role = _persona(known.get("agent_name"), known.get("agent_role"))
        hours = _as_hours(known.get("hours"))
        availability = _as_availability(known.get("agent_availability"))
        timezone = _zone(_as_text(known.get("timezone")) or default_timezone).key
        _check_schedule(hours, availability, timezone)

        return cls(
            name=_as_text(known.get("name")),
            agent_name=agent_name,
            agent_role=agent_role,
            handoff_phrases=_as_phrase_list(known.get("handoff_phrases")),
            hours=hours,
            services=_as_list(known.get("services")),
            policies=_as_list(known.get("policies")),
            tone=_as_text(known.get("tone")),
            what_it_may_promise=_as_list(known.get("what_it_may_promise")),
            what_it_escalates=_as_list(known.get("what_it_escalates")),
            agent_availability=availability,
            team_hours_behavior=_as_team_hours_behavior(known.get("team_hours_behavior")),
            away_message=_as_text(known.get("away_message")),
            timezone=timezone,
            raw_markdown=text,
            body=body,
            extra=extra,
        )

    def business_hours(self) -> BusinessHours:
        """The ``hours`` mapping parsed in this profile's time zone.

        Raises:
            ValueError: when an entry cannot be parsed (the message names it).
        """
        return parse_business_hours(self.hours, timezone=self.timezone)


__all__ = [
    "AgentAvailability",
    "BusinessHours",
    "BusinessProfile",
    "TeamHoursBehavior",
    "parse_business_hours",
]
