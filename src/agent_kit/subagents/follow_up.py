"""The follow-up subagent: the 24h/3d/7d ladder from the ``follow-up`` skill.

It builds the message for the current step and schedules the next job, so the ladder
advances once per customer. Whether the message may be sent at all is decided by
``AgentService`` (a customer reply cancels the ladder).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from agent_kit.agent.skills import SkillLibrary
from agent_kit.domain import Contact, JobKind, ScheduledJob
from agent_kit.ports import Scheduler

_EMPTY_NAME = re.compile(r"\s+,|,\s*,|\s{2,}")


@dataclass(frozen=True, slots=True)
class FollowUpOutcome:
    """The message to send now (if any) and the next rung of the ladder."""

    message: str | None = None
    next_job: ScheduledJob | None = None


class FollowUpBuilder:
    """Renders the step message and schedules the next one."""

    def __init__(
        self,
        scheduler: Scheduler,
        skills: SkillLibrary,
        *,
        schedule_hours: Sequence[int] = (24, 72, 168),
        skill_name: str = "follow-up",
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self._scheduler = scheduler
        self._skills = skills
        self._schedule = tuple(schedule_hours)
        self._skill_name = skill_name
        self._now = now or (lambda: datetime.now(UTC))

    def steps(self) -> dict[str, str]:
        """The step templates declared by the skill, keyed by hour offset."""
        skill = self._skills.get(self._skill_name)
        if skill is None:
            return {}
        raw = skill.extra.get("steps")
        if not isinstance(raw, dict):
            return {}
        return {str(hour): str(template) for hour, template in raw.items()}

    def current_step(self, job: ScheduledJob) -> int | None:
        """The hour offset this job belongs to (payload first, then the schedule)."""
        payload_step = job.payload.get("step_hours")
        if isinstance(payload_step, int):
            return payload_step
        return self._schedule[0] if self._schedule else None

    def next_step(self, hours: int) -> int | None:
        """The hour offset after ``hours``, or ``None`` on the last rung."""
        following = [step for step in self._schedule if step > hours]
        return following[0] if following else None

    async def run(self, job: ScheduledJob, *, contact: Contact | None = None) -> FollowUpOutcome:
        """Build this step's message and schedule the next step."""
        hours = self.current_step(job)
        if hours is None:
            return FollowUpOutcome()
        template = self.steps().get(str(hours))
        if template is None:
            return FollowUpOutcome()

        now = self._now()
        message = _render(template, contact.name if contact is not None else "")
        following = self.next_step(hours)
        if following is None:
            return FollowUpOutcome(message=message)

        due = now + timedelta(hours=following - hours)
        next_job = ScheduledJob(
            id=f"{job.id}-{following}",
            conversation=job.conversation,
            kind=JobKind.FOLLOW_UP,
            due=due,
            payload={"step_hours": following, "scheduled_at": now.isoformat()},
        )
        await self._scheduler.schedule(due, next_job)
        return FollowUpOutcome(message=message, next_job=next_job)


def _render(template: str, name: str) -> str:
    text = template.replace("{name}", name.strip())
    return _EMPTY_NAME.sub(lambda match: "," if "," in match.group(0) else " ", text).strip()


__all__ = ["FollowUpBuilder", "FollowUpOutcome"]
