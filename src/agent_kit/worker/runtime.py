"""Worker runtime: inbound batches and scheduled jobs, in and out.

``Worker.run_forever`` is one loop with three duties per tick:

1. **Email poll** — when ``settings.email_enabled``, fetch unseen mail through the
   IMAP poller and enqueue it like any other inbound message.
2. **Queue** — ``ports.queue.dequeue_batch()``; for every conversation, skip and
   ``ack`` when the stored conversation is ``InboxStatus.OPEN`` (a human owns it,
   audit ``{"skipped": "human_in_control"}``), otherwise
   ``agent_service.handle_batch(ref, messages)``, send ``result.reply`` through the
   channel gateway and ``ack``. Any exception is audited as an error and the batch is
   ``requeue``d so the next tick retries it.
3. **Scheduler** — ``ports.scheduler.due(now)`` gives the follow-ups and reminders to
   run; the reply of ``agent_service.handle_job(job)`` is sent the same way.

``AgentService`` contract used here (implemented by ``agent_kit.agent.service``):
``handle_batch(ref, messages)`` returning an object with a ``reply`` attribute and
``handle_job(job)`` returning the same shape or ``None``.

``SIGTERM``/``SIGINT`` stop the loop between ticks: the in-flight batch finishes, the
email poller task is cancelled cleanly and ``run_forever`` returns.

The heartbeat is published twice: in memory (:class:`WorkerHealth`, the object a gateway
sharing the process reads) and as a ``worker_health`` ``guardrail`` event in the audit
log every ``heartbeat_seconds`` (30 s by default) and immediately on an error or a dead
letter, so ``GET /health`` in another process can read the last one.
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
import signal
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Protocol
from uuid import uuid4

from agent_kit.config import Settings
from agent_kit.domain import (
    AuditEvent,
    AuditEventType,
    ConversationRef,
    InboundMessage,
    ScheduledJob,
)
from agent_kit.guardrails.data.pii_masking import install_pii_masking
from agent_kit.guardrails.data.retention import Retention, RetentionPruner
from agent_kit.guardrails.inbound.human_in_control import HumanInControl
from agent_kit.guardrails.loader import GuardrailsConfig, load_guardrails_config
from agent_kit.guardrails.ops.dead_letter import DeadLetter, dead_letter_event
from agent_kit.guardrails.ops.error_alert import ErrorAlert, error_alert_event
from agent_kit.guardrails.ops.health import (
    DEFAULT_HEARTBEAT_SECONDS,
    HEARTBEAT_DEAD_LETTER,
    HEARTBEAT_ERROR,
    WorkerHealth,
    heartbeat_event,
    worker_health,
)
from agent_kit.ports import Ports

logger = logging.getLogger(__name__)


class AgentReply(Protocol):
    """Result of one agent run: the text to send back, when there is one."""

    @property
    def reply(self) -> str | None: ...


class AgentServicePort(Protocol):
    """The part of ``AgentService`` the worker drives."""

    async def handle_batch(
        self, ref: ConversationRef, messages: Sequence[InboundMessage]
    ) -> AgentReply:
        """Run the agent for one conversation batch."""
        ...

    async def handle_job(self, job: ScheduledJob) -> AgentReply | None:
        """Run one scheduled job (follow-up or reminder)."""
        ...


class EmailPollerPort(Protocol):
    """The part of ``EmailPoller`` the worker drives."""

    async def poll_once(self) -> list[tuple[ConversationRef, InboundMessage]]:
        """Return the newly fetched messages, grouped with their conversation."""
        ...


@dataclass(frozen=True, slots=True)
class TickResult:
    """What one worker tick did, for logs and tests."""

    batches: int = 0
    jobs: int = 0
    emails: int = 0


class Worker:
    """Consumes the queue and the scheduler and answers customers."""

    def __init__(
        self,
        settings: Settings,
        ports: Ports,
        agent_service: AgentServicePort,
        *,
        email_poller: EmailPollerPort | None = None,
        idle_seconds: float = 1.0,
        guardrails: GuardrailsConfig | None = None,
        clock: Callable[[], datetime] | None = None,
        health: WorkerHealth | None = None,
        heartbeat_seconds: float | None = None,
    ) -> None:
        self._settings = settings
        self._ports = ports
        self._agent_service = agent_service
        self._idle_seconds = idle_seconds
        self._email_poller = (
            email_poller if email_poller is not None else _build_email_poller(settings)
        )
        self._stop = asyncio.Event()
        self._guardrails = guardrails or _load_guardrails(settings)
        self._clock = clock or (lambda: datetime.now(UTC))
        self._health = health if health is not None else worker_health()
        self._dead_letter = DeadLetter(self._guardrails.max_requeue_attempts)
        self._error_alert = ErrorAlert(
            window_minutes=self._guardrails.error_rate_window_minutes,
            threshold=self._guardrails.error_rate_threshold,
        )
        self._retention = Retention(
            RetentionPruner(
                retention_days=self._guardrails.retention_days,
                audit=ports.audit,
                store=ports.store,
            )
        )
        self._attempts: dict[str, int] = {}
        self._error_times: list[datetime] = []
        self._alerted = False
        self._last_prune: date | None = None
        #: Seconds between two persisted heartbeat snapshots (errors bypass it).
        self._heartbeat_seconds = (
            DEFAULT_HEARTBEAT_SECONDS if heartbeat_seconds is None else heartbeat_seconds
        )
        self._persisted_at: datetime | None = None

    @property
    def health(self) -> WorkerHealth:
        """The heartbeat this worker updates on every tick."""
        return self._health

    @property
    def email_poller(self) -> EmailPollerPort | None:
        """The IMAP poller, when the email channel is enabled."""
        return self._email_poller

    def request_stop(self) -> None:
        """Ask ``run_forever`` to return after the current tick."""
        self._stop.set()

    async def run_once(self) -> TickResult:
        """Run one poll/dequeue/schedule cycle and report what it did."""
        now = self._clock()
        emails = await self._poll_email()
        batches = await self._drain_queue()
        jobs = await self._run_due_jobs()
        await self._run_retention(now)
        self._health.record_tick(now)
        await self._persist_heartbeat(now)
        result = TickResult(batches=batches, jobs=jobs, emails=emails)
        if batches or jobs or emails:
            logger.info("worker tick batches=%d jobs=%d emails=%d", batches, jobs, emails)
        return result

    async def run_forever(self) -> None:
        """Loop until ``request_stop`` or a termination signal arrives."""
        install_pii_masking(self._guardrails.pii_patterns)
        self._install_stop_handlers()
        logger.info("worker started")
        try:
            while not self._stop.is_set():
                await self.run_once()
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._stop.wait(), timeout=self._idle_seconds)
        finally:
            logger.info("worker stopped")

    # --- duties -----------------------------------------------------------
    async def _poll_email(self) -> int:
        poller = self._email_poller
        if poller is None:
            return 0
        try:
            pairs = await poller.poll_once()
        except Exception:
            logger.exception("email polling failed; retrying on the next tick")
            return 0
        for ref, message in pairs:
            await self._ports.queue.enqueue(ref, message)
        return len(pairs)

    async def _drain_queue(self) -> int:
        batch = await self._ports.queue.dequeue_batch()
        for ref, messages in batch:
            await self._handle_batch(ref, messages)
        return len(batch)

    async def _handle_batch(self, ref: ConversationRef, messages: Sequence[InboundMessage]) -> None:
        conversation = await self._ports.store.get(ref)
        # The rule (which status means a human owns a conversation) lives in the
        # guardrails package; the worker keeps its fast path: no turn is built.
        if conversation is not None and HumanInControl.holds(conversation.status):
            await self._audit(
                ref,
                AuditEventType.MESSAGE,
                {"skipped": "human_in_control", "count": len(messages)},
            )
            await self._ports.queue.ack(ref)
            logger.info("skipping batch: a human owns %s", ref.key)
            return
        try:
            result = await self._agent_service.handle_batch(ref, messages)
            if result.reply:
                await self._ports.gateway_for(ref.channel).send(ref, result.reply)
        except Exception as exc:
            now = self._clock()
            await self._audit(
                ref, AuditEventType.ERROR, {"error": str(exc), "count": len(messages)}
            )
            self._health.record_error(now)
            await self._persist_heartbeat(now, reason=HEARTBEAT_ERROR, force=True)
            await self._maybe_alert(ref, now)
            attempts = self._attempts.get(ref.key, 0) + 1
            self._attempts[ref.key] = attempts
            if self._dead_letter.should_move(attempts) and await self._move_to_dead_letter(ref):
                self._attempts.pop(ref.key, None)
                self._health.record_dead_letter()
                await self._persist_heartbeat(now, reason=HEARTBEAT_DEAD_LETTER, force=True)
                await self._ports.audit.record(
                    dead_letter_event(ref, attempts=attempts, error=str(exc))
                )
                if self._ports.inbox is not None:
                    await self._ports.inbox.add_private_note(ref, self._dead_letter.note())
                logger.error(
                    "batch for %s moved to the dead-letter list after %d attempts",
                    ref.key,
                    attempts,
                )
                return
            await self._ports.queue.requeue(ref, messages)
            logger.exception(
                "batch failed for %s; requeued %d messages (attempt %d)",
                ref.key,
                len(messages),
                attempts,
            )
            return
        self._attempts.pop(ref.key, None)
        await self._ports.queue.ack(ref)

    async def _run_due_jobs(self) -> int:
        jobs = await self._ports.scheduler.due(datetime.now(UTC))
        for job in jobs:
            try:
                result = await self._agent_service.handle_job(job)
                if result is not None and result.reply:
                    await self._ports.gateway_for(job.conversation.channel).send(
                        job.conversation, result.reply
                    )
            except Exception as exc:
                now = self._clock()
                await self._audit(
                    job.conversation,
                    AuditEventType.ERROR,
                    {"error": str(exc), "job": job.id},
                )
                self._health.record_error(now)
                await self._persist_heartbeat(now, reason=HEARTBEAT_ERROR, force=True)
                await self._maybe_alert(job.conversation, now)
                logger.exception("scheduled job %s failed", job.id)
        return len(jobs)

    async def _run_retention(self, now: datetime) -> None:
        """Prune once a day, even when the tick had no other work."""
        if self._last_prune == now.date():
            return
        try:
            report = await self._retention.apply(now)
        except Exception:
            logger.exception("retention prune failed; retrying on the next tick")
            return
        self._last_prune = now.date()
        logger.info(
            "retention pruned audit=%d transcripts=%d skipped=%s",
            report.deleted_audit,
            report.deleted_transcripts,
            ",".join(report.skipped) or "none",
        )

    async def _persist_heartbeat(
        self,
        now: datetime,
        *,
        reason: str = "tick",
        force: bool = False,
    ) -> None:
        """Publish the heartbeat to the audit log, at most every ``heartbeat_seconds``.

        A periodic beat is what lets ``GET /health`` in another process tell a live
        worker from a dead one; ``force`` skips the interval so an error or a dead
        letter is visible immediately.
        """
        if not force and self._persisted_at is not None:
            elapsed = now - self._persisted_at
            if elapsed < timedelta(seconds=self._heartbeat_seconds):
                return
        self._persisted_at = now
        try:
            await self._ports.audit.record(heartbeat_event(self._health, at=now, reason=reason))
        except Exception:
            # A heartbeat is an operational nicety: it never fails a tick.
            logger.exception("could not persist the worker heartbeat")

    async def _maybe_alert(self, ref: ConversationRef, now: datetime) -> None:
        """Notify the team once when the error rate passes the configured threshold."""
        self._error_times = self._error_alert.in_window(
            [*self._error_times, now],
            now,
        )
        count = len(self._error_times)
        if not self._error_alert.should_alert(count):
            self._alerted = False
            return
        if self._alerted:
            return
        self._alerted = True
        await self._ports.notifier.notify(
            self._guardrails.alert_recipient, self._error_alert.message(count)
        )
        await self._ports.audit.record(
            error_alert_event(
                ref,
                count=count,
                window_minutes=self._guardrails.error_rate_window_minutes,
                threshold=self._guardrails.error_rate_threshold,
            )
        )

    async def _move_to_dead_letter(self, ref: ConversationRef) -> bool:
        """Move the in-flight batch when the wired queue supports a dead-letter list."""
        move = getattr(self._ports.queue, "dead_letter", None)
        if not callable(move):
            return False
        result = move(ref)
        if inspect.isawaitable(result):
            await result
        return True

    async def _audit(
        self, ref: ConversationRef, event_type: AuditEventType, data: dict[str, object]
    ) -> None:
        await self._ports.audit.record(
            AuditEvent(
                id=f"worker-{uuid4().hex}",
                conversation=ref,
                type=event_type,
                data=dict(data),
            )
        )

    # --- shutdown ---------------------------------------------------------
    def _install_stop_handlers(self) -> None:
        """Turn SIGTERM/SIGINT into a graceful stop (best effort per platform)."""
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                loop.add_signal_handler(sig, self.request_stop)
            except (NotImplementedError, RuntimeError, AttributeError):
                # Windows event loops cannot watch signals; fall back to signal.signal.
                with contextlib.suppress(ValueError, OSError):
                    signal.signal(sig, lambda *_: loop.call_soon_threadsafe(self.request_stop))


def _load_guardrails(settings: Settings) -> GuardrailsConfig:
    """Read the guardrails file, falling back to the shipped defaults when it is absent."""
    path = Path(settings.guardrails_config_path)
    if not path.exists():
        logger.warning(
            "no guardrails file at %s: using the shipped defaults",
            settings.guardrails_config_path,
        )
        return GuardrailsConfig()
    return load_guardrails_config(path)


def _build_email_poller(settings: Settings) -> EmailPollerPort | None:
    """Create the IMAP poller for an email-enabled deployment."""
    if not settings.email_enabled:
        return None
    # Imported lazily: the worker only touches the mail adapter when email is on.
    from agent_kit.adapters.channels.email_imap.gateway import EmailIMAPGateway, EmailPoller

    gateway = EmailIMAPGateway(
        imap_host=settings.imap_host or "",
        imap_port=settings.imap_port,
        imap_user=settings.imap_user or "",
        imap_password=_secret(settings.imap_password),
        imap_mailbox=settings.imap_mailbox,
        smtp_host=settings.smtp_host or "",
        smtp_port=settings.smtp_port,
        smtp_user=settings.smtp_user,
        smtp_password=_secret(settings.smtp_password),
        smtp_starttls=settings.smtp_starttls,
        from_address=settings.email_from or "",
    )
    return EmailPoller(gateway, poll_seconds=settings.imap_poll_seconds)


def _secret(value: object) -> str:
    """Return the plain text of an optional secret setting."""
    getter = getattr(value, "get_secret_value", None)
    if callable(getter):
        plain = getter()
        return plain if isinstance(plain, str) else ""
    return value if isinstance(value, str) else ""


__all__ = [
    "AgentReply",
    "AgentServicePort",
    "EmailPollerPort",
    "TickResult",
    "Worker",
]
