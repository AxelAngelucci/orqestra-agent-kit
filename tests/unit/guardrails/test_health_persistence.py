"""The worker heartbeat as a durable audit snapshot (cross-process ``/health``)."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

from tests.contract.support import MemoryAuditLog

from agent_kit.domain import AuditEventType
from agent_kit.guardrails.ops.health import (
    HEARTBEAT_ERROR,
    HEARTBEAT_LOOKBACK,
    HEARTBEAT_STALE_AFTER,
    HEARTBEAT_TICK,
    WORKER_HEALTH,
    WorkerHealth,
    heartbeat_event,
    heartbeat_is_fresh,
    latest_heartbeat,
)

NOW = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
EARLIER = NOW - timedelta(minutes=5)


class PlainAudit:
    """An audit sink without the optional ``read_since`` reader."""

    async def record(self, event: object) -> None:
        del event


class TestHeartbeatEvent:
    def test_the_snapshot_becomes_a_guardrail_event(self) -> None:
        event = heartbeat_event(
            WorkerHealth(last_tick_at=NOW, last_error_at=EARLIER, dead_letters=2),
            at=NOW,
            reason=HEARTBEAT_TICK,
        )

        assert event.type is AuditEventType.GUARDRAIL
        assert event.at == NOW
        assert event.data == {
            "guardrail": WORKER_HEALTH,
            "action": "permit",
            "reason": HEARTBEAT_TICK,
            "severity": "info",
            "last_tick_at": NOW.isoformat(),
            "last_error_at": EARLIER.isoformat(),
            "dead_letters": 2,
        }

    def test_the_event_carries_an_out_of_band_conversation(self) -> None:
        event = heartbeat_event(WorkerHealth(), at=NOW)

        assert event.conversation.channel_account_id == "worker"
        assert event.conversation.customer_id == "worker"

    def test_an_error_heartbeat_is_marked_as_such(self) -> None:
        event = heartbeat_event(WorkerHealth(last_tick_at=NOW), at=NOW, reason=HEARTBEAT_ERROR)

        assert event.data["reason"] == HEARTBEAT_ERROR


class TestSnapshotRoundTrip:
    def test_a_snapshot_is_read_back_into_a_heartbeat(self) -> None:
        original = WorkerHealth(last_tick_at=NOW, last_error_at=EARLIER, dead_letters=3)

        restored = WorkerHealth.from_snapshot(original.snapshot())

        assert restored.snapshot() == original.snapshot()

    def test_an_empty_snapshot_is_read_back_as_absent(self) -> None:
        restored = WorkerHealth.from_snapshot(
            {"last_tick_at": None, "last_error_at": None, "dead_letters": "1"}
        )

        assert restored.last_tick_at is None
        assert restored.dead_letters == 1


class TestFreshness:
    def test_an_absent_heartbeat_is_not_fresh(self) -> None:
        assert heartbeat_is_fresh(WorkerHealth(), now=NOW) is False

    def test_a_recent_tick_is_fresh(self) -> None:
        assert heartbeat_is_fresh(WorkerHealth(last_tick_at=NOW), now=NOW) is True

    def test_a_tick_older_than_the_window_is_stale(self) -> None:
        stale = WorkerHealth(last_tick_at=NOW - HEARTBEAT_STALE_AFTER - timedelta(seconds=1))

        assert heartbeat_is_fresh(stale, now=NOW) is False


class TestLatestHeartbeat:
    async def test_it_reads_the_last_snapshot_from_the_audit_log(self) -> None:
        audit = MemoryAuditLog()
        await audit.record(
            heartbeat_event(
                WorkerHealth(last_tick_at=EARLIER, dead_letters=1),
                at=EARLIER,
                reason=HEARTBEAT_TICK,
            )
        )
        await audit.record(
            heartbeat_event(
                WorkerHealth(last_tick_at=NOW, dead_letters=2), at=NOW, reason=HEARTBEAT_TICK
            )
        )

        stored = await latest_heartbeat(audit, now=NOW, lookback=HEARTBEAT_LOOKBACK)

        assert stored is not None
        assert stored.last_tick_at == NOW
        assert stored.dead_letters == 2

    async def test_it_ignores_the_events_outside_the_lookback(self) -> None:
        audit = MemoryAuditLog()
        outside = NOW - HEARTBEAT_LOOKBACK - timedelta(minutes=1)
        await audit.record(
            heartbeat_event(WorkerHealth(last_tick_at=outside), at=outside, reason=HEARTBEAT_TICK)
        )

        assert await latest_heartbeat(audit, now=NOW, lookback=HEARTBEAT_LOOKBACK) is None

    async def test_it_ignores_other_guardrail_events(self) -> None:
        audit = MemoryAuditLog()
        other = replace(
            heartbeat_event(WorkerHealth(), at=NOW),
            data={"guardrail": "dead_letter", "action": "block", "reason": "max_requeue_attempts"},
        )
        await audit.record(other)

        assert await latest_heartbeat(audit, now=NOW, lookback=HEARTBEAT_LOOKBACK) is None

    async def test_a_sink_without_a_reader_reports_no_snapshot(self) -> None:
        assert await latest_heartbeat(PlainAudit(), now=NOW, lookback=HEARTBEAT_LOOKBACK) is None
