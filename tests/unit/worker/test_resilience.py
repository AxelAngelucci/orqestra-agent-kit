"""Worker resilience duties: dead letters, error alerts, retention and heartbeat."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from tests.contract.support import (
    MemoryApprovalStore,
    MemoryAuditLog,
    MemoryCalendar,
    MemoryConversationStore,
    MemoryCRM,
    MemoryERP,
    MemoryInbox,
    MemoryKnowledgeBase,
    MemoryNotifier,
    MemoryScheduler,
)

from agent_kit.adapters.queue.memory import MemoryQueue
from agent_kit.config import Settings
from agent_kit.domain import (
    AuditEventType,
    Channel,
    ConversationRef,
    InboundMessage,
)
from agent_kit.guardrails.loader import GuardrailsConfig
from agent_kit.guardrails.ops.health import (
    HEARTBEAT_ERROR,
    HEARTBEAT_TICK,
    WORKER_HEALTH,
    WorkerHealth,
)
from agent_kit.ports import Ports
from agent_kit.worker.runtime import Worker

NOW = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)


@dataclass
class FailingAgent:
    error: Exception = field(default_factory=lambda: RuntimeError("model down"))
    calls: int = 0

    async def handle_batch(self, ref: ConversationRef, messages: Sequence[InboundMessage]) -> Any:
        self.calls += 1
        raise self.error

    async def handle_job(self, job: Any) -> None:
        raise self.error


@dataclass
class DeletableAudit(MemoryAuditLog):
    cutoffs: list[datetime] = field(default_factory=list)
    deleted: int = 1

    async def delete_older_than(self, cutoff: datetime) -> int:
        self.cutoffs.append(cutoff)
        return self.deleted


@dataclass
class DeletableStore(MemoryConversationStore):
    cutoffs: list[datetime] = field(default_factory=list)
    deleted: int = 2

    async def delete_older_than(self, cutoff: datetime) -> int:
        self.cutoffs.append(cutoff)
        return self.deleted


@dataclass
class Clock:
    value: datetime = NOW

    def __call__(self) -> datetime:
        return self.value


def ref(customer_id: str = "+5491100000000") -> ConversationRef:
    return ConversationRef(
        channel=Channel.WHATSAPP, channel_account_id="acct", customer_id=customer_id
    )


def inbound(conversation: ConversationRef, message_id: str = "m-1") -> InboundMessage:
    return InboundMessage(
        id=message_id,
        conversation=conversation,
        sender_id=conversation.customer_id,
        text="hola",
        received_at=NOW,
    )


def build_ports(
    *,
    queue: MemoryQueue | None = None,
    audit: MemoryAuditLog | None = None,
    store: MemoryConversationStore | None = None,
    inbox: MemoryInbox | None = None,
    notifier: MemoryNotifier | None = None,
) -> Ports:
    return Ports(
        crm=MemoryCRM(),
        erp=MemoryERP(),
        calendar=MemoryCalendar(),
        knowledge=MemoryKnowledgeBase(),
        store=store or MemoryConversationStore(),
        queue=queue or MemoryQueue(debounce_seconds=0.0),
        audit=audit or MemoryAuditLog(),
        approvals=MemoryApprovalStore(),
        scheduler=MemoryScheduler(),
        notifier=notifier or MemoryNotifier(),
        channels={Channel.WHATSAPP: _Gateway()},
        inbox=inbox,
    )


@dataclass
class _Gateway:
    channel: Channel = Channel.WHATSAPP
    sent: list[tuple[ConversationRef, str]] = field(default_factory=list)

    async def parse_inbound(self, payload: bytes, headers: dict[str, str]) -> None:
        return None

    async def send(self, conversation: ConversationRef, text: str) -> None:
        self.sent.append((conversation, text))


def worker(
    ports: Ports,
    agent: FailingAgent,
    *,
    guardrails: GuardrailsConfig | None = None,
    clock: Clock | None = None,
    health: WorkerHealth | None = None,
    heartbeat_seconds: float | None = None,
) -> Worker:
    return Worker(
        Settings(_env_file=None),
        ports,
        agent,
        email_poller=None,
        idle_seconds=0.01,
        guardrails=guardrails or GuardrailsConfig(),
        clock=clock or Clock(),
        health=health or WorkerHealth(),
        heartbeat_seconds=heartbeat_seconds,
    )


class TestDeadLetters:
    async def test_after_the_configured_attempts_the_batch_is_dead_lettered(self) -> None:
        queue = MemoryQueue(debounce_seconds=0.0)
        inbox = MemoryInbox()
        audit = MemoryAuditLog()
        ports = build_ports(queue=queue, audit=audit, inbox=inbox)
        agent = FailingAgent()
        runner = worker(
            ports,
            agent,
            guardrails=GuardrailsConfig(max_requeue_attempts=2, error_rate_threshold=10),
        )
        conversation = ref()
        await queue.enqueue(conversation, inbound(conversation))

        await runner.run_once()
        assert queue.dead_letter_count == 0

        await runner.run_once()

        assert queue.dead_letter_count == 1
        assert await queue.list_dead_letters() == [(conversation, [inbound(conversation)])]
        assert inbox.notes
        assert "lista de mensajes muertos" in inbox.notes[-1][1]
        critical = [
            event
            for event in audit.events
            if event.type is AuditEventType.GUARDRAIL and event.data.get("severity") == "critical"
        ]
        assert [event.data["guardrail"] for event in critical] == ["dead_letter"]

    async def test_success_resets_the_attempt_counter(self) -> None:
        queue = MemoryQueue(debounce_seconds=0.0)
        ports = build_ports(queue=queue)
        conversation = ref()

        class FlakyAgent(FailingAgent):
            async def handle_batch(
                self, ref: ConversationRef, messages: Sequence[InboundMessage]
            ) -> Any:
                self.calls += 1
                if self.calls == 1:
                    raise RuntimeError("transient")
                return _Reply("ok")

        runner = worker(
            ports,
            FlakyAgent(),
            guardrails=GuardrailsConfig(max_requeue_attempts=2, error_rate_threshold=10),
        )
        await queue.enqueue(conversation, inbound(conversation))
        await runner.run_once()
        await runner.run_once()
        await queue.enqueue(conversation, inbound(conversation, "m-2"))
        await runner.run_once()

        assert queue.dead_letter_count == 0


@dataclass
class _Reply:
    reply: str | None


class TestErrorAlert:
    async def test_more_errors_than_the_threshold_notifies_and_audits_critical(self) -> None:
        notifier = MemoryNotifier()
        audit = MemoryAuditLog()
        ports = build_ports(audit=audit, notifier=notifier)
        agent = FailingAgent()
        runner = worker(
            ports,
            agent,
            guardrails=GuardrailsConfig(
                error_rate_threshold=1,
                error_rate_window_minutes=10,
                max_requeue_attempts=100,
                alert_recipient="ops@example.com",
            ),
        )
        first, second = ref("+5491100000001"), ref("+5491100000002")
        await ports.queue.enqueue(first, inbound(first))
        await ports.queue.enqueue(second, inbound(second, "m-2"))

        await runner.run_once()

        assert notifier.notifications
        assert notifier.notifications[0][0] == "ops@example.com"
        alerts = [
            event
            for event in audit.events
            if event.type is AuditEventType.GUARDRAIL
            and event.data.get("guardrail") == "error_alert"
        ]
        assert alerts[-1].data["severity"] == "critical"


class TestRetentionDuty:
    async def test_it_prunes_once_per_day(self) -> None:
        audit = DeletableAudit()
        store = DeletableStore()
        ports = build_ports(audit=audit, store=store)
        clock = Clock()
        runner = worker(
            ports,
            FailingAgent(),
            guardrails=GuardrailsConfig(retention_days=30, error_rate_threshold=100),
            clock=clock,
        )

        await runner.run_once()
        await runner.run_once()

        assert len(audit.cutoffs) == 1
        assert len(store.cutoffs) == 1
        assert audit.cutoffs[0] == NOW - timedelta(days=30)
        assert store.cutoffs[0] == NOW - timedelta(days=30)

        clock.value = NOW + timedelta(days=1)
        await runner.run_once()

        assert len(audit.cutoffs) == 2


class TestHeartbeat:
    async def test_the_tick_and_the_error_update_the_shared_status(self) -> None:
        health = WorkerHealth()
        ports = build_ports()
        conversation = ref()
        await ports.queue.enqueue(conversation, inbound(conversation))
        runner = worker(ports, FailingAgent(), health=health)

        await runner.run_once()

        snapshot = health.snapshot()
        assert snapshot["last_tick_at"] == NOW.isoformat()
        assert snapshot["last_error_at"] == NOW.isoformat()
        assert snapshot["dead_letters"] == 0


def heartbeats(audit: MemoryAuditLog) -> list[dict[str, Any]]:
    """The persisted ``worker_health`` snapshots, in recording order."""
    return [
        dict(event.data)
        for event in audit.events
        if event.type is AuditEventType.GUARDRAIL and event.data.get("guardrail") == WORKER_HEALTH
    ]


class TestHeartbeatPersistence:
    async def test_a_tick_publishes_the_snapshot_to_the_audit_log(self) -> None:
        audit = MemoryAuditLog()
        ports = build_ports(audit=audit)
        runner = worker(ports, FailingAgent())

        await runner.run_once()

        published = heartbeats(audit)
        assert len(published) == 1
        assert published[0]["reason"] == HEARTBEAT_TICK
        assert published[0]["last_tick_at"] == NOW.isoformat()

    async def test_the_beat_respects_the_configured_interval(self) -> None:
        audit = MemoryAuditLog()
        ports = build_ports(audit=audit)
        clock = Clock()
        runner = worker(ports, FailingAgent(), clock=clock, heartbeat_seconds=60.0)

        await runner.run_once()
        await runner.run_once()

        assert len(heartbeats(audit)) == 1

        clock.value = NOW + timedelta(seconds=61)
        await runner.run_once()

        assert len(heartbeats(audit)) == 2

    async def test_a_failed_batch_publishes_an_error_heartbeat_at_once(self) -> None:
        audit = MemoryAuditLog()
        ports = build_ports(audit=audit)
        conversation = ref()
        await ports.queue.enqueue(conversation, inbound(conversation))
        runner = worker(
            ports,
            FailingAgent(),
            guardrails=GuardrailsConfig(error_rate_threshold=100),
            heartbeat_seconds=3600.0,
        )

        await runner.run_once()

        published = heartbeats(audit)
        assert next(snapshot["reason"] for snapshot in published) == HEARTBEAT_ERROR
        assert published[0]["last_error_at"] == NOW.isoformat()
