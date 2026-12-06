"""Tests for the in-memory scheduler."""

from __future__ import annotations

from datetime import timedelta

import pytest
from tests.contract import suite as conformance

from agent_kit.adapters.scheduler.memory import MemoryScheduler
from agent_kit.domain import JobKind, ScheduledJob
from agent_kit.ports import Scheduler

NOW = conformance.NOW


def test_memory_scheduler_satisfies_the_scheduler_port() -> None:
    assert isinstance(MemoryScheduler(), Scheduler)


async def test_memory_scheduler_conformance() -> None:
    await conformance.check_scheduler(MemoryScheduler(), conformance.make_ref())


async def test_memory_scheduler_returns_jobs_by_run_time() -> None:
    scheduler = MemoryScheduler()
    ref = conformance.make_ref()
    late = ScheduledJob(
        id="job-late", conversation=ref, kind=JobKind.FOLLOW_UP, due=NOW + timedelta(hours=2)
    )
    early = ScheduledJob(
        id="job-early", conversation=ref, kind=JobKind.REMINDER, due=NOW + timedelta(hours=1)
    )

    await scheduler.schedule(late.due, late)
    await scheduler.schedule(early.due, early)

    assert [job.id for job in await scheduler.due(NOW + timedelta(hours=3))] == [
        "job-early",
        "job-late",
    ]


async def test_memory_scheduler_reschedules_by_job_id() -> None:
    scheduler = MemoryScheduler()
    ref = conformance.make_ref()
    job = ScheduledJob(id="job-1", conversation=ref, kind=JobKind.FOLLOW_UP, due=NOW)
    later = ScheduledJob(
        id="job-1", conversation=ref, kind=JobKind.FOLLOW_UP, due=NOW + timedelta(hours=4)
    )

    await scheduler.schedule(job.due, job)
    await scheduler.schedule(later.due, later)

    assert await scheduler.due(NOW) == [], "rescheduling replaces the pending job"
    assert [item.id for item in await scheduler.due(NOW + timedelta(hours=5))] == ["job-1"]
    assert scheduler.scheduled() == []


async def test_memory_scheduler_hides_jobs_from_other_conversations_until_due() -> None:
    scheduler = MemoryScheduler()
    first = conformance.make_ref(customer_id="cust-1")
    second = conformance.make_ref(customer_id="cust-2")
    await scheduler.schedule(
        NOW, ScheduledJob(id="a", conversation=first, kind=JobKind.FOLLOW_UP, due=NOW)
    )
    await scheduler.schedule(
        NOW + timedelta(days=1),
        ScheduledJob(id="b", conversation=second, kind=JobKind.FOLLOW_UP, due=NOW),
    )

    claimed = await scheduler.due(NOW)

    assert [job.conversation.key for job in claimed] == [first.key]
    assert [job.id for job in scheduler.scheduled()] == ["b"]


@pytest.mark.parametrize("offset_hours", [1, 24, 168])
async def test_memory_scheduler_respects_the_follow_up_ladder(offset_hours: int) -> None:
    scheduler = MemoryScheduler()
    ref = conformance.make_ref()
    at = NOW + timedelta(hours=offset_hours)
    await scheduler.schedule(
        at, ScheduledJob(id=f"job-{offset_hours}", conversation=ref, kind=JobKind.FOLLOW_UP, due=at)
    )

    assert await scheduler.due(at - timedelta(seconds=1)) == []
    assert [job.id for job in await scheduler.due(at)] == [f"job-{offset_hours}"]
