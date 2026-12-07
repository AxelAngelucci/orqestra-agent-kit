"""The availability schedule: does the agent or the team answer right now?

The business declares in ``NEGOCIO.md`` when the agent may answer
(``agent_availability``) and what happens to a message that arrives while the agent
is off (``team_hours_behavior``). This module turns that declaration plus the
current instant into one :class:`ScheduleDecision`; ``AgentService`` applies it
before the graph runs and before a scheduled job is sent.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from agent_kit.domain.business import AgentAvailability, BusinessProfile, TeamHoursBehavior

#: What the agent does with the batch: answer it, hand it to the team, or stay quiet.
ScheduleAction = Literal["answer", "handoff", "silent"]

#: Reasons carried by a :class:`ScheduleDecision`.
ALWAYS = "always"
AGENT_WINDOW = "agent_window"
TEAM_WINDOW = "team_window"


@dataclass(frozen=True, slots=True)
class ScheduleDecision:
    """What the agent may do with a batch, and why."""

    action: ScheduleAction
    reason: str


def _now(now: datetime, clock: Callable[[], datetime] | None) -> datetime:
    if clock is None:
        return now
    return clock()


def decide(
    business: BusinessProfile,
    now: datetime,
    *,
    clock: Callable[[], datetime] | None = None,
) -> ScheduleDecision:
    """Decide whether the agent answers, hands off or stays silent at ``now``.

    ``clock`` wins over ``now`` when it is given, which lets a caller hold one
    injectable clock for the whole service.

    Raises:
        ValueError: when the profile is scheduled but its ``hours`` cannot be parsed
            or ``now`` is naive.
    """
    moment = _now(now, clock)
    availability = business.agent_availability
    if availability is AgentAvailability.ALWAYS:
        return ScheduleDecision(action="answer", reason=ALWAYS)

    inside_team_hours = business.business_hours().is_within(moment)
    agent_answers = inside_team_hours is (availability is AgentAvailability.BUSINESS_HOURS)
    if agent_answers:
        return ScheduleDecision(action="answer", reason=AGENT_WINDOW)
    if business.team_hours_behavior is TeamHoursBehavior.SILENT:
        return ScheduleDecision(action="silent", reason=TEAM_WINDOW)
    return ScheduleDecision(action="handoff", reason=TEAM_WINDOW)


def next_agent_window(business: BusinessProfile, now: datetime) -> datetime:
    """The next instant after ``now`` at which the agent may answer.

    Under ``business_hours`` that is the opening of the next window; under
    ``outside_business_hours`` it is the moment the team goes off duty, which is when
    the agent takes over.

    Raises:
        ValueError: when the profile has no usable hours.
    """
    hours = business.business_hours()
    if business.agent_availability is AgentAvailability.BUSINESS_HOURS:
        return hours.next_opening(now)
    return hours.next_closing(now)


def utc_now() -> datetime:
    """The default clock of the service."""
    return datetime.now(UTC)


__all__ = [
    "AGENT_WINDOW",
    "ALWAYS",
    "TEAM_WINDOW",
    "ScheduleAction",
    "ScheduleDecision",
    "decide",
    "next_agent_window",
    "utc_now",
]
