"""Ops guardrails: dead letters, error alerts and the worker heartbeat."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from tests.unit.guardrails.support import context

from agent_kit.adapters.queue.memory import MemoryQueue
from agent_kit.domain import AuditEventType
from agent_kit.guardrails.ops.dead_letter import (
    DEAD_LETTER,
    DeadLetter,
    dead_letter_event,
)
from agent_kit.guardrails.ops.error_alert import (
    ERROR_ALERT,
    ERROR_RATE,
    ErrorAlert,
    error_alert_event,
)
from agent_kit.guardrails.ops.health import WorkerHealth

NOW = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)


class TestDeadLetter:
    def test_the_batch_moves_after_the_configured_attempts(self) -> None:
        rule = DeadLetter(max_requeue_attempts=3)

        assert rule.should_move(1) is False
        assert rule.should_move(2) is False
        assert rule.should_move(3) is True
        assert rule.name == DEAD_LETTER

    def test_its_audit_event_is_critical(self) -> None:
        event = dead_letter_event(context().conversation, attempts=3, error="boom")

        assert event.type is AuditEventType.GUARDRAIL
        assert event.data["guardrail"] == DEAD_LETTER
        assert event.data["severity"] == "critical"
        assert event.data["action"] == "block"
        assert event.data["reason"] == "max_requeue_attempts"
        assert event.data["attempts"] == 3


class TestMemoryQueueDeadLetters:
    async def test_an_in_flight_batch_moves_to_the_dead_letter_list(self) -> None:
        queue = MemoryQueue(debounce_seconds=0.0)
        ref = context().conversation
        message = context().messages[0]
        await queue.enqueue(ref, message)
        await queue.dequeue_batch()

        await queue.dead_letter(ref)

        assert await queue.list_dead_letters() == [(ref, [message])]
        assert queue.dead_letter_count == 1


class TestErrorAlert:
    def test_it_fires_only_above_the_threshold(self) -> None:
        rule = ErrorAlert(window_minutes=10, threshold=5)

        assert rule.should_alert(5) is False
        assert rule.should_alert(6) is True

    def test_it_counts_only_the_events_inside_the_window(self) -> None:
        rule = ErrorAlert(window_minutes=10, threshold=5)

        inside = [NOW, NOW - timedelta(minutes=2)]
        outside = [NOW - timedelta(minutes=11)]

        assert rule.in_window(inside + outside, NOW) == inside

    def test_its_audit_event_is_critical(self) -> None:
        event = error_alert_event(context().conversation, count=6, window_minutes=10, threshold=5)

        assert event.type is AuditEventType.GUARDRAIL
        assert event.data["guardrail"] == ERROR_ALERT
        assert event.data["severity"] == "critical"
        assert event.data["reason"] == ERROR_RATE
        assert event.data["count"] == 6


class TestWorkerHealth:
    def test_it_tracks_the_last_tick_the_last_error_and_the_dead_letters(self) -> None:
        health = WorkerHealth()

        health.record_tick(NOW)
        health.record_error(NOW + timedelta(minutes=1))
        health.record_dead_letter()
        health.record_dead_letter()

        assert health.snapshot() == {
            "last_tick_at": NOW.isoformat(),
            "last_error_at": (NOW + timedelta(minutes=1)).isoformat(),
            "dead_letters": 2,
        }
