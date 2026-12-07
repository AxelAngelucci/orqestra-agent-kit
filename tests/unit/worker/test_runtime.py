"""Unit tests for the worker runtime and its entry point."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from tests.contract.support import (
    NOW,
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
from agent_kit.domain import (
    AuditEventType,
    Channel,
    ConversationRef,
    InboundMessage,
    InboxStatus,
    JobKind,
    ScheduledJob,
)
from agent_kit.guardrails.ops.health import WORKER_HEALTH
from agent_kit.ports import Ports
from agent_kit.worker import __main__ as worker_main
from agent_kit.worker.runtime import TickResult, Worker

CUSTOMER = "+15551112222"
PHONE_NUMBER_ID = "1234567890"


@dataclass
class FakeResult:
    """Stand-in for the agent run result (the ``AgentService`` contract)."""

    reply: str | None


@dataclass
class FakeAgentService:
    """Stands in for ``agent_kit.agent.service.AgentService``."""

    reply: str | None = "Hola Ada"
    job_reply: str | None = "Recordatorio"
    error: Exception | None = None
    batches: list[tuple[ConversationRef, list[InboundMessage]]] = field(default_factory=list)
    jobs: list[ScheduledJob] = field(default_factory=list)

    async def handle_batch(
        self, ref: ConversationRef, messages: Sequence[InboundMessage]
    ) -> FakeResult:
        if self.error is not None:
            raise self.error
        self.batches.append((ref, list(messages)))
        return FakeResult(self.reply)

    async def handle_job(self, job: ScheduledJob) -> FakeResult | None:
        if self.error is not None:
            raise self.error
        self.jobs.append(job)
        return FakeResult(self.job_reply)


@dataclass
class RecordingGateway:
    """Channel gateway that records what the worker sends."""

    channel: Channel
    sent: list[tuple[ConversationRef, str]] = field(default_factory=list)

    async def parse_inbound(self, payload: bytes, headers: dict[str, str]) -> InboundMessage | None:
        raise AssertionError("the worker never parses inbound payloads")

    async def send(self, ref: ConversationRef, text: str) -> None:
        self.sent.append((ref, text))


@dataclass
class FakeEmailPoller:
    """Stands in for ``EmailPoller``."""

    messages: list[tuple[ConversationRef, InboundMessage]] = field(default_factory=list)
    calls: int = 0

    async def poll_once(self) -> list[tuple[ConversationRef, InboundMessage]]:
        self.calls += 1
        delivered = list(self.messages)
        self.messages.clear()
        return delivered


def whatsapp_ref(customer_id: str = CUSTOMER) -> ConversationRef:
    return ConversationRef(
        channel=Channel.WHATSAPP,
        channel_account_id=PHONE_NUMBER_ID,
        customer_id=customer_id,
    )


def inbound(ref: ConversationRef, message_id: str = "wamid.1") -> InboundMessage:
    return InboundMessage(
        id=message_id,
        conversation=ref,
        sender_id=ref.customer_id,
        text="Quiero un turno",
        received_at=NOW,
    )


def make_settings(**overrides: Any) -> Settings:
    return Settings(_env_file=None, **overrides)


def email_settings() -> Settings:
    return make_settings(
        email_enabled=True,
        imap_host="imap.example.com",
        imap_user="bot@example.com",
        imap_password="imap-password",
        smtp_host="smtp.example.com",
        email_from="ventas@concesionaria.example",
    )


@dataclass
class Harness:
    """Everything one worker test needs."""

    ports: Ports
    agent: FakeAgentService
    gateway: RecordingGateway
    settings: Settings
    poller: FakeEmailPoller = field(default_factory=FakeEmailPoller)

    def worker(self, **kwargs: Any) -> Worker:
        return Worker(
            self.settings,
            self.ports,
            self.agent,
            email_poller=self.poller if self.settings.email_enabled else None,
            idle_seconds=0.01,
            **kwargs,
        )


def build_harness(*, settings: Settings | None = None) -> Harness:
    gateway = RecordingGateway(channel=Channel.WHATSAPP)
    ports = Ports(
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
        channels={Channel.WHATSAPP: gateway},
        inbox=None,
    )
    return Harness(
        ports=ports,
        agent=FakeAgentService(),
        gateway=gateway,
        settings=settings if settings is not None else make_settings(),
    )


async def enqueue(harness: Harness, ref: ConversationRef, message: InboundMessage) -> None:
    await harness.ports.queue.enqueue(ref, message)


def audit_events(harness: Harness) -> list[Any]:
    """The audit events of the worker's own work.

    The persisted heartbeat is filtered out: it is a duty of its own and has its own
    test (``test_resilience.TestHeartbeatPersistence``).
    """
    audit: MemoryAuditLog = harness.ports.audit  # type: ignore[assignment]
    return [
        event
        for event in audit.events
        if not (
            event.type is AuditEventType.GUARDRAIL and event.data.get("guardrail") == WORKER_HEALTH
        )
    ]


class TestRunOnce:
    async def test_batch_is_handled_and_the_reply_sent(self) -> None:
        harness = build_harness()
        ref = whatsapp_ref()
        await enqueue(harness, ref, inbound(ref))

        tick = await harness.worker().run_once()

        assert tick == TickResult(batches=1, jobs=0, emails=0)
        assert len(harness.agent.batches) == 1
        assert harness.agent.batches[0][0] == ref
        assert harness.gateway.sent == [(ref, "Hola Ada")]
        queue: MemoryQueue = harness.ports.queue  # type: ignore[assignment]
        assert queue.pending == {}
        assert queue.in_flight == {}

    async def test_messages_of_one_conversation_are_handled_together(self) -> None:
        harness = build_harness()
        ref = whatsapp_ref()
        await enqueue(harness, ref, inbound(ref, "wamid.1"))
        await enqueue(harness, ref, inbound(ref, "wamid.2"))

        await harness.worker().run_once()

        assert [message.id for message in harness.agent.batches[0][1]] == ["wamid.1", "wamid.2"]

    async def test_human_in_control_conversation_is_skipped_and_acked(self) -> None:
        harness = build_harness()
        ref = whatsapp_ref()
        await harness.ports.store.set_status(ref, InboxStatus.OPEN)
        await enqueue(harness, ref, inbound(ref))

        await harness.worker().run_once()

        assert harness.agent.batches == []
        assert harness.gateway.sent == []
        events = audit_events(harness)
        assert len(events) == 1
        assert events[0].type is AuditEventType.MESSAGE
        assert events[0].conversation == ref
        assert events[0].data == {"skipped": "human_in_control", "count": 1}
        queue: MemoryQueue = harness.ports.queue  # type: ignore[assignment]
        assert queue.pending == {}
        assert queue.in_flight == {}

    async def test_agent_failure_is_audited_and_the_batch_requeued(self) -> None:
        harness = build_harness()
        harness.agent.error = RuntimeError("llm timeout")
        ref = whatsapp_ref()
        await enqueue(harness, ref, inbound(ref))

        await harness.worker().run_once()

        assert harness.gateway.sent == []
        events = audit_events(harness)
        assert len(events) == 1
        assert events[0].type is AuditEventType.ERROR
        assert events[0].data["error"] == "llm timeout"
        queue: MemoryQueue = harness.ports.queue  # type: ignore[assignment]
        assert [message.id for _, messages in queue.pending.values() for message in messages] == [
            "wamid.1"
        ]

    async def test_gateway_failure_is_audited_and_the_batch_requeued(self) -> None:
        harness = build_harness()

        class FailingGateway(RecordingGateway):
            async def send(self, ref: ConversationRef, text: str) -> None:
                raise RuntimeError("channel down")

        failing = FailingGateway(channel=Channel.WHATSAPP)
        harness.ports.channels[Channel.WHATSAPP] = failing
        ref = whatsapp_ref()
        await enqueue(harness, ref, inbound(ref))

        await harness.worker().run_once()

        assert audit_events(harness)[0].type is AuditEventType.ERROR
        assert audit_events(harness)[0].data["error"] == "channel down"

    async def test_a_missing_conversation_runs_the_agent(self) -> None:
        harness = build_harness()
        ref = whatsapp_ref()
        await enqueue(harness, ref, inbound(ref))

        await harness.worker().run_once()

        assert len(harness.agent.batches) == 1
        stored = await harness.ports.store.get(ref)
        assert stored is None  # the worker never creates conversations itself

    async def test_reply_with_no_text_sends_nothing(self) -> None:
        harness = build_harness()
        harness.agent.reply = None
        ref = whatsapp_ref()
        await enqueue(harness, ref, inbound(ref))

        await harness.worker().run_once()

        assert len(harness.agent.batches) == 1
        assert harness.gateway.sent == []


class TestSchedulerTick:
    async def test_due_jobs_are_handled_and_their_reply_sent(self) -> None:
        harness = build_harness()
        ref = whatsapp_ref()
        job = ScheduledJob(
            id="job-1",
            conversation=ref,
            kind=JobKind.FOLLOW_UP,
            due=datetime.now(UTC) - timedelta(minutes=1),
            payload={"step": 1},
        )
        await harness.ports.scheduler.schedule(job.due, job)

        tick = await harness.worker().run_once()

        assert tick == TickResult(batches=0, jobs=1, emails=0)
        assert [job.id for job in harness.agent.jobs] == ["job-1"]
        assert harness.gateway.sent == [(ref, "Recordatorio")]

    async def test_jobs_that_are_not_due_yet_wait(self) -> None:
        harness = build_harness()
        ref = whatsapp_ref()
        job = ScheduledJob(
            id="job-future",
            conversation=ref,
            kind=JobKind.REMINDER,
            due=datetime.now(UTC) + timedelta(hours=1),
        )
        await harness.ports.scheduler.schedule(job.due, job)

        tick = await harness.worker().run_once()

        assert tick.jobs == 0
        assert harness.agent.jobs == []

    async def test_job_without_a_reply_sends_nothing(self) -> None:
        harness = build_harness()
        harness.agent.job_reply = None
        ref = whatsapp_ref()
        job = ScheduledJob(
            id="job-2", conversation=ref, kind=JobKind.FOLLOW_UP, due=datetime.now(UTC)
        )
        await harness.ports.scheduler.schedule(job.due, job)

        await harness.worker().run_once()

        assert harness.gateway.sent == []


class TestEmailPolling:
    async def test_polled_mail_is_enqueued_and_processed(self) -> None:
        harness = build_harness(settings=email_settings())
        ref = ConversationRef(
            channel=Channel.EMAIL,
            channel_account_id="ventas@concesionaria.example",
            customer_id="ada@example.com",
            inbox_conversation_id="<msg-1@example.com>",
        )
        harness.ports.channels[Channel.EMAIL] = RecordingGateway(channel=Channel.EMAIL)
        harness.poller.messages = [(ref, inbound(ref, "<msg-1@example.com>"))]

        tick = await harness.worker().run_once()

        assert tick.emails == 1
        assert harness.poller.calls == 1
        assert len(harness.agent.batches) == 1
        email_gateway: RecordingGateway = harness.ports.channels[Channel.EMAIL]  # type: ignore[assignment]
        assert email_gateway.sent == [(ref, "Hola Ada")]

    async def test_polling_is_disabled_by_default(self) -> None:
        harness = build_harness()

        tick = await harness.worker().run_once()

        assert tick.emails == 0
        assert harness.poller.calls == 0

    def test_worker_builds_an_email_poller_when_email_is_enabled(self) -> None:
        harness = build_harness(settings=email_settings())

        worker = Worker(harness.settings, harness.ports, harness.agent, idle_seconds=0.01)

        assert worker.email_poller is not None

    def test_worker_has_no_email_poller_without_the_email_channel(self) -> None:
        harness = build_harness()

        worker = Worker(harness.settings, harness.ports, harness.agent, idle_seconds=0.01)

        assert worker.email_poller is None


class TestRunForever:
    async def test_run_forever_stops_gracefully(self) -> None:
        harness = build_harness()
        ref = whatsapp_ref()
        await enqueue(harness, ref, inbound(ref))
        worker = harness.worker()

        task = asyncio.create_task(worker.run_forever())
        await asyncio.sleep(0.05)
        worker.request_stop()
        await asyncio.wait_for(task, timeout=2)

        assert len(harness.agent.batches) == 1
        assert harness.gateway.sent == [(ref, "Hola Ada")]

    async def test_run_forever_survives_an_idle_loop(self) -> None:
        harness = build_harness()
        worker = harness.worker()

        task = asyncio.create_task(worker.run_forever())
        await asyncio.sleep(0.05)
        worker.request_stop()
        await asyncio.wait_for(task, timeout=2)

        assert task.exception() is None


class TestEntryPoint:
    def test_load_factory_resolves_a_dotted_reference(self) -> None:
        assert worker_main.load_factory("json:dumps") is json.dumps

    def test_load_factory_explains_a_missing_module(self) -> None:
        with pytest.raises(RuntimeError, match="AGENT_KIT_PORTS_FACTORY"):
            worker_main.load_factory(
                "agent_kit_missing_module:build_ports", env_var="AGENT_KIT_PORTS_FACTORY"
            )

    def test_main_wires_the_configured_factories(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls: dict[str, Any] = {}

        class FakeWorker:
            def __init__(self, settings: Settings, ports: Any, agent_service: Any) -> None:
                calls["ports"] = ports
                calls["agent_service"] = agent_service

            async def run_forever(self) -> None:
                calls["ran"] = True

        def fake_load_factory(reference: str, env_var: str | None = None) -> Any:
            assert reference
            if env_var == worker_main.PORTS_FACTORY_ENV:
                return lambda settings: "ports"
            assert env_var == worker_main.AGENT_SERVICE_FACTORY_ENV
            return lambda settings, ports: "agent"

        monkeypatch.setattr(
            worker_main,
            "get_settings",
            lambda: make_settings(),
        )
        monkeypatch.setattr(worker_main, "load_factory", fake_load_factory)
        monkeypatch.setattr(worker_main, "Worker", FakeWorker)

        assert worker_main.main() == 0
        assert calls["ports"] == "ports"
        assert calls["agent_service"] == "agent"
        assert calls["ran"] is True
