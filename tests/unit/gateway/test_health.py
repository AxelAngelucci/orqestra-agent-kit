"""``GET /health`` reports the worker heartbeat next to the adapters."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from tests.contract.support import (
    MemoryApprovalStore,
    MemoryAuditLog,
    MemoryCalendar,
    MemoryConversationStore,
    MemoryCRM,
    MemoryERP,
    MemoryKnowledgeBase,
    MemoryNotifier,
    MemoryQueue,
    MemoryScheduler,
)

from agent_kit.config import Settings
from agent_kit.gateway.app import build_app
from agent_kit.guardrails.ops.health import WorkerHealth, heartbeat_event
from agent_kit.ports import Ports

NOW = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
ERROR_AT = datetime(2026, 1, 15, 12, 5, tzinfo=UTC)


def build_ports(audit: MemoryAuditLog | None = None) -> Ports:
    return Ports(
        crm=MemoryCRM(),
        erp=MemoryERP(),
        calendar=MemoryCalendar(),
        knowledge=MemoryKnowledgeBase(),
        store=MemoryConversationStore(),
        queue=MemoryQueue(),
        audit=audit or MemoryAuditLog(),
        approvals=MemoryApprovalStore(),
        scheduler=MemoryScheduler(),
        notifier=MemoryNotifier(),
        channels={},
        inbox=None,
    )


def test_health_reports_the_worker_heartbeat_fields() -> None:
    health = WorkerHealth(last_tick_at=NOW, last_error_at=ERROR_AT, dead_letters=2)
    app = build_app(Settings(_env_file=None), build_ports(), health=health)

    with TestClient(app) as client:
        body = client.get("/health").json()

    assert body["worker"] == {
        "last_tick_at": NOW.isoformat(),
        "last_error_at": ERROR_AT.isoformat(),
        "dead_letters": 2,
    }
    assert body["worker_source"] == "process"


def test_health_reports_an_empty_heartbeat_before_the_first_tick() -> None:
    app = build_app(Settings(_env_file=None), build_ports(), health=WorkerHealth())

    with TestClient(app) as client:
        body = client.get("/health").json()

    assert body["worker"] == {
        "last_tick_at": None,
        "last_error_at": None,
        "dead_letters": 0,
    }
    assert body["worker_source"] == "process"


def test_a_fresh_process_heartbeat_wins_over_the_stored_one() -> None:
    audit = MemoryAuditLog()
    stored = WorkerHealth(last_tick_at=NOW - timedelta(minutes=1), dead_letters=9)
    audit.events.append(heartbeat_event(stored, at=NOW - timedelta(minutes=1)))
    app = build_app(
        Settings(_env_file=None),
        build_ports(audit),
        health=WorkerHealth(last_tick_at=NOW, dead_letters=1),
        clock=lambda: NOW,
    )

    with TestClient(app) as client:
        body = client.get("/health").json()

    assert body["worker"]["dead_letters"] == 1
    assert body["worker_source"] == "process"


def test_health_reads_the_stored_heartbeat_when_the_process_one_is_stale() -> None:
    audit = MemoryAuditLog()
    stored = WorkerHealth(
        last_tick_at=NOW - timedelta(minutes=5), last_error_at=ERROR_AT, dead_letters=4
    )
    audit.events.append(heartbeat_event(stored, at=NOW - timedelta(minutes=5)))
    stale = WorkerHealth(last_tick_at=NOW - timedelta(hours=1), dead_letters=0)
    app = build_app(Settings(_env_file=None), build_ports(audit), health=stale, clock=lambda: NOW)

    with TestClient(app) as client:
        body = client.get("/health").json()

    assert body["worker"] == {
        "last_tick_at": (NOW - timedelta(minutes=5)).isoformat(),
        "last_error_at": ERROR_AT.isoformat(),
        "dead_letters": 4,
    }
    assert body["worker_source"] == "audit"


def test_a_stale_process_heartbeat_without_a_stored_one_is_still_reported() -> None:
    stale = WorkerHealth(last_tick_at=NOW - timedelta(hours=1), dead_letters=7)
    app = build_app(Settings(_env_file=None), build_ports(), health=stale, clock=lambda: NOW)

    with TestClient(app) as client:
        body = client.get("/health").json()

    assert body["worker"]["dead_letters"] == 7
    assert body["worker_source"] == "process"
