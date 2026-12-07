"""``GET /health`` reports the worker heartbeat next to the adapters."""

from __future__ import annotations

from datetime import UTC, datetime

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
from agent_kit.guardrails.ops.health import WorkerHealth
from agent_kit.ports import Ports

NOW = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
ERROR_AT = datetime(2026, 1, 15, 12, 5, tzinfo=UTC)


def build_ports() -> Ports:
    return Ports(
        crm=MemoryCRM(),
        erp=MemoryERP(),
        calendar=MemoryCalendar(),
        knowledge=MemoryKnowledgeBase(),
        store=MemoryConversationStore(),
        queue=MemoryQueue(),
        audit=MemoryAuditLog(),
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


def test_health_reports_an_empty_heartbeat_before_the_first_tick() -> None:
    app = build_app(Settings(_env_file=None), build_ports(), health=WorkerHealth())

    with TestClient(app) as client:
        body = client.get("/health").json()

    assert body["worker"] == {
        "last_tick_at": None,
        "last_error_at": None,
        "dead_letters": 0,
    }
