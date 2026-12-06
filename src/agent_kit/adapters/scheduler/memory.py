"""In-memory scheduler (default: follow-ups live in the worker process).

Jobs are keyed by id, so scheduling the same job again moves it instead of
duplicating it. ``due`` claims a job by removing it: a job is handed out at most
once, which is what the port promises.
"""

from __future__ import annotations

from datetime import datetime

from agent_kit.domain.scheduling import ScheduledJob


class MemoryScheduler:
    """``Scheduler`` port backed by a dictionary of pending jobs."""

    def __init__(self) -> None:
        self._jobs: dict[str, tuple[datetime, ScheduledJob]] = {}

    async def schedule(self, at: datetime, job: ScheduledJob) -> None:
        """Schedule ``job`` at ``at``; scheduling the same id again replaces it."""
        self._jobs[job.id] = (at, job)

    async def due(self, now: datetime) -> list[ScheduledJob]:
        """Claim the jobs scheduled at or before ``now``, earliest first."""
        runnable = sorted(
            (run_at, job_id) for job_id, (run_at, _) in self._jobs.items() if run_at <= now
        )
        return [self._jobs.pop(job_id)[1] for _, job_id in runnable]

    def scheduled(self) -> list[ScheduledJob]:
        """Pending jobs in run order, for admin views and tests."""
        return [
            job for _, job in sorted(self._jobs.values(), key=lambda item: (item[0], item[1].id))
        ]


__all__ = ["MemoryScheduler"]
