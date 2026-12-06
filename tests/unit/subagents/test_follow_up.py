"""The follow-up subagent: the 24h/3d/7d ladder and the next scheduled job."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from tests.contract.support import MemoryScheduler
from tests.unit.agent.support import contact, follow_up_job, ref

from agent_kit.agent.skills import SkillLibrary
from agent_kit.domain import JobKind, ScheduledJob
from agent_kit.subagents.follow_up import FollowUpBuilder

NOW = datetime(2026, 1, 20, 12, 0, tzinfo=UTC)
SKILLS = SkillLibrary.from_directory("config/skills")


def builder(scheduler: MemoryScheduler | None = None) -> FollowUpBuilder:
    return FollowUpBuilder(
        scheduler or MemoryScheduler(),
        SKILLS,
        schedule_hours=(24, 72, 168),
        now=lambda: NOW,
    )


async def test_first_step_uses_the_24h_message_and_schedules_the_next() -> None:
    scheduler = MemoryScheduler()
    job = follow_up_job(payload={"step_hours": 24})

    outcome = await builder(scheduler).run(job, contact=contact(name="Ana"))

    assert outcome.message is not None
    assert "Ana" in outcome.message
    assert outcome.next_job is not None
    assert outcome.next_job.payload["step_hours"] == 72
    assert outcome.next_job.due == NOW + timedelta(hours=48)
    assert scheduler.scheduled[0][0] == NOW + timedelta(hours=48)


async def test_last_step_schedules_nothing() -> None:
    scheduler = MemoryScheduler()
    job = follow_up_job(payload={"step_hours": 168})

    outcome = await builder(scheduler).run(job)

    assert outcome.message is not None
    assert outcome.next_job is None
    assert scheduler.scheduled == []


async def test_unknown_step_produces_no_message() -> None:
    scheduler = MemoryScheduler()
    job = follow_up_job(payload={"step_hours": 5})

    outcome = await builder(scheduler).run(job)

    assert outcome.message is None
    assert outcome.next_job is None


async def test_message_without_a_contact_name_reads_naturally() -> None:
    job = follow_up_job(payload={"step_hours": 24})

    outcome = await builder().run(job)

    assert outcome.message is not None
    assert "Hola ," not in outcome.message
    assert "{name}" not in outcome.message


async def test_next_job_keeps_the_conversation_and_the_kind() -> None:
    job = follow_up_job(payload={"step_hours": 24})

    outcome = await builder().run(job)

    assert outcome.next_job is not None
    assert outcome.next_job.conversation == ref()
    assert outcome.next_job.kind is JobKind.FOLLOW_UP
    assert isinstance(outcome.next_job, ScheduledJob)


async def test_scheduled_at_is_recorded_for_the_skip_rule() -> None:
    job = follow_up_job(payload={"step_hours": 24})

    outcome = await builder().run(job)

    assert outcome.next_job is not None
    assert outcome.next_job.payload["scheduled_at"] == NOW.isoformat()
