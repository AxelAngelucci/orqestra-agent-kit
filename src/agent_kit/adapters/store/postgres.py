"""PostgreSQL implementations of the store, audit, approval and scheduler ports.

One :class:`PostgresDatabase` owns the ``async_engine``; every adapter takes it, so
the API process and the worker share a single connection pool and a single
``create_tables()`` (idempotent, safe to call from both processes at boot).

The schema is declared with SQLAlchemy Core (no ORM): the tables are small, the
queries are explicit and nothing here needs lazy loading.

Message payloads are stored as JSON, which keeps the transcript readable and lets
the domain add an attachment field without a migration.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, Literal

from sqlalchemy import (
    Column,
    DateTime,
    ForeignKey,
    Integer,
    MetaData,
    String,
    Table,
    delete,
    func,
    insert,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import RowMapping
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from agent_kit.domain.audit import AuditEvent, AuditEventType
from agent_kit.domain.channel import Channel, InboxStatus
from agent_kit.domain.conversation import Conversation, Message
from agent_kit.domain.handoff import Approval, ApprovalStatus
from agent_kit.domain.messages import (
    Attachment,
    AttachmentKind,
    ConversationRef,
    InboundMessage,
    OutboundMessage,
)
from agent_kit.domain.scheduling import JobKind, ScheduledJob

#: Schema of every table the adapters in this module own.
metadata = MetaData()

conversations = Table(
    "conversations",
    metadata,
    Column("conversation_key", String(512), primary_key=True),
    Column("channel", String(32), nullable=False),
    Column("channel_account_id", String(255), nullable=False),
    Column("customer_id", String(255), nullable=False),
    Column("inbox_conversation_id", String(255), nullable=True),
    Column("status", String(32), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=True),
)

conversation_messages = Table(
    "conversation_messages",
    metadata,
    Column(
        "conversation_key",
        String(512),
        ForeignKey("conversations.conversation_key", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("position", Integer, primary_key=True),
    Column("kind", String(32), nullable=False),
    Column("payload", JSONB, nullable=False),
)

audit_events = Table(
    "audit_events",
    metadata,
    Column("id", String(255), primary_key=True),
    Column("conversation_key", String(512), nullable=False, index=True),
    Column("channel", String(32), nullable=False),
    Column("channel_account_id", String(255), nullable=False),
    Column("customer_id", String(255), nullable=False),
    Column("inbox_conversation_id", String(255), nullable=True),
    Column("type", String(32), nullable=False, index=True),
    Column("data", JSONB, nullable=False),
    Column("at", DateTime(timezone=True), nullable=False, index=True),
    Column("duration_ms", Integer, nullable=True),
)

approvals = Table(
    "approvals",
    metadata,
    Column("id", String(255), primary_key=True),
    Column("conversation_key", String(512), nullable=False),
    Column("channel", String(32), nullable=False),
    Column("channel_account_id", String(255), nullable=False),
    Column("customer_id", String(255), nullable=False),
    Column("inbox_conversation_id", String(255), nullable=True),
    Column("tool", String(255), nullable=False),
    Column("args", JSONB, nullable=False),
    Column("status", String(32), nullable=False),
    Column("decided_by", String(255), nullable=True),
)

scheduled_jobs = Table(
    "scheduled_jobs",
    metadata,
    Column("id", String(255), primary_key=True),
    Column("conversation_key", String(512), nullable=False),
    Column("channel", String(32), nullable=False),
    Column("channel_account_id", String(255), nullable=False),
    Column("customer_id", String(255), nullable=False),
    Column("inbox_conversation_id", String(255), nullable=True),
    Column("kind", String(32), nullable=False),
    Column("run_at", DateTime(timezone=True), nullable=False, index=True),
    Column("due", DateTime(timezone=True), nullable=False),
    Column("payload", JSONB, nullable=False),
)


class PostgresDatabase:
    """Owns the ``async_engine`` shared by every Postgres adapter."""

    def __init__(self, dsn: str, *, echo: bool = False) -> None:
        self._engine = create_async_engine(dsn, echo=echo, pool_pre_ping=True)

    @property
    def engine(self) -> AsyncEngine:
        """The shared engine; adapters and health checks use it directly."""
        return self._engine

    async def create_tables(self) -> None:
        """Create every table if it does not exist yet (idempotent)."""
        async with self._engine.begin() as connection:
            await connection.run_sync(metadata.create_all)

    async def dispose(self) -> None:
        """Close the connection pool (shutdown and tests)."""
        await self._engine.dispose()


class PostgresConversationStore:
    """``ConversationStore`` on Postgres: one row per conversation, one per message."""

    def __init__(self, database: PostgresDatabase) -> None:
        self.database = database

    async def get(self, ref: ConversationRef) -> Conversation | None:
        async with self.database.engine.connect() as connection:
            row = (
                (
                    await connection.execute(
                        select(conversations).where(conversations.c.conversation_key == ref.key)
                    )
                )
                .mappings()
                .first()
            )
            if row is None:
                return None
            message_rows = (
                (
                    await connection.execute(
                        select(conversation_messages)
                        .where(conversation_messages.c.conversation_key == ref.key)
                        .order_by(conversation_messages.c.position)
                    )
                )
                .mappings()
                .all()
            )
        return _conversation(row, message_rows)

    async def upsert(self, ref: ConversationRef) -> Conversation:
        async with self.database.engine.begin() as connection:
            await connection.execute(
                pg_insert(conversations)
                .values(
                    **_ref_columns(ref),
                    status=InboxStatus.PENDING.value,
                    updated_at=_now(),
                )
                .on_conflict_do_nothing(index_elements=["conversation_key"])
            )
        stored = await self.get(ref)
        if stored is None:  # pragma: no cover - the insert above guarantees the row
            raise RuntimeError(f"conversation {ref.key} disappeared after upsert")
        return stored

    async def append_history(self, ref: ConversationRef, messages: Sequence[Message]) -> None:
        if not messages:
            return
        await self.upsert(ref)
        async with self.database.engine.begin() as connection:
            position = await _next_position(connection, ref.key)
            rows = []
            for offset, message in enumerate(messages):
                kind, payload = _message_row(message)
                rows.append(
                    {
                        "conversation_key": ref.key,
                        "position": position + offset,
                        "kind": kind,
                        "payload": payload,
                    }
                )
            await connection.execute(insert(conversation_messages), rows)
            await connection.execute(
                update(conversations)
                .where(conversations.c.conversation_key == ref.key)
                .values(updated_at=_now())
            )

    async def set_status(self, ref: ConversationRef, status: InboxStatus) -> None:
        await self.upsert(ref)
        async with self.database.engine.begin() as connection:
            await connection.execute(
                update(conversations)
                .where(conversations.c.conversation_key == ref.key)
                .values(status=status.value, updated_at=_now())
            )

    async def list_conversations(self) -> list[Conversation]:
        async with self.database.engine.connect() as connection:
            rows = (
                (
                    await connection.execute(
                        select(conversations).order_by(conversations.c.conversation_key)
                    )
                )
                .mappings()
                .all()
            )
            message_rows = (
                (
                    await connection.execute(
                        select(conversation_messages).order_by(
                            conversation_messages.c.conversation_key,
                            conversation_messages.c.position,
                        )
                    )
                )
                .mappings()
                .all()
            )

        grouped: dict[str, list[RowMapping]] = defaultdict(list)
        for message_row in message_rows:
            grouped[str(message_row["conversation_key"])].append(message_row)
        return [_conversation(row, grouped.get(str(row["conversation_key"]), [])) for row in rows]

    async def delete_older_than(self, cutoff: datetime) -> int:
        """Delete the conversations untouched since before ``cutoff`` and their messages.

        Both deletes share one transaction, so a prune never leaves a transcript
        without its conversation row. Returns the number of conversations removed.
        """
        async with self.database.engine.begin() as connection:
            stale = select(conversations.c.conversation_key).where(
                conversations.c.updated_at.is_not(None), conversations.c.updated_at < cutoff
            )
            keys = list((await connection.execute(stale)).scalars().all())
            if not keys:
                return 0
            await connection.execute(
                delete(conversation_messages).where(
                    conversation_messages.c.conversation_key.in_(keys)
                )
            )
            result = await connection.execute(
                delete(conversations).where(conversations.c.conversation_key.in_(keys))
            )
        return int(result.rowcount or 0)


class PostgresAuditLog:
    """``AuditLog`` on Postgres, with a filtered read for the admin views."""

    def __init__(self, database: PostgresDatabase) -> None:
        self.database = database

    async def record(self, event: AuditEvent) -> None:
        async with self.database.engine.begin() as connection:
            await connection.execute(
                insert(audit_events).values(
                    **_ref_columns(event.conversation),
                    id=event.id,
                    type=event.type.value,
                    data=event.data,
                    at=event.at,
                    duration_ms=event.duration_ms,
                )
            )

    async def for_conversation(
        self,
        conversation: ConversationRef,
        *,
        event_type: AuditEventType | None = None,
    ) -> list[AuditEvent]:
        """Events of one conversation, oldest first, optionally filtered by type."""
        statement = (
            select(audit_events)
            .where(audit_events.c.conversation_key == conversation.key)
            .order_by(audit_events.c.at, audit_events.c.id)
        )
        if event_type is not None:
            statement = statement.where(audit_events.c.type == event_type.value)
        async with self.database.engine.connect() as connection:
            rows = (await connection.execute(statement)).mappings().all()
        return [_audit_event(row) for row in rows]

    async def read_since(
        self,
        moment: datetime,
        *,
        event_type: AuditEventType | None = None,
    ) -> list[AuditEvent]:
        """Events recorded at or after ``moment``, oldest first, optionally by type.

        The read side of the sink: ``GET /health`` finds the last persisted worker
        heartbeat with it and the handoff review reads the window of a report.
        """
        statement = (
            select(audit_events)
            .where(audit_events.c.at >= moment)
            .order_by(audit_events.c.at, audit_events.c.id)
        )
        if event_type is not None:
            statement = statement.where(audit_events.c.type == event_type.value)
        async with self.database.engine.connect() as connection:
            rows = (await connection.execute(statement)).mappings().all()
        return [_audit_event(row) for row in rows]

    async def delete_older_than(self, cutoff: datetime) -> int:
        """Delete the events recorded before ``cutoff`` (retention duty)."""
        async with self.database.engine.begin() as connection:
            result = await connection.execute(
                delete(audit_events).where(audit_events.c.at < cutoff)
            )
        return int(result.rowcount or 0)


class PostgresApprovalStore:
    """``ApprovalStore`` on Postgres for the ``/admin/approvals`` endpoints."""

    def __init__(self, database: PostgresDatabase) -> None:
        self.database = database

    async def create(self, approval: Approval) -> Approval:
        async with self.database.engine.begin() as connection:
            await connection.execute(
                insert(approvals).values(
                    **_ref_columns(approval.conversation),
                    id=approval.id,
                    tool=approval.tool,
                    args=approval.args,
                    status=approval.status.value,
                    decided_by=approval.decided_by,
                )
            )
        return approval

    async def get(self, approval_id: str) -> Approval | None:
        async with self.database.engine.connect() as connection:
            row = (
                (await connection.execute(select(approvals).where(approvals.c.id == approval_id)))
                .mappings()
                .first()
            )
        return _approval(row) if row is not None else None

    async def decide(
        self,
        approval_id: str,
        status: Literal["approved", "rejected"],
        decided_by: str,
    ) -> Approval:
        async with self.database.engine.begin() as connection:
            row = (
                (
                    await connection.execute(
                        update(approvals)
                        .where(approvals.c.id == approval_id)
                        .values(status=ApprovalStatus(status).value, decided_by=decided_by)
                        .returning(approvals)
                    )
                )
                .mappings()
                .first()
            )
        if row is None:
            raise LookupError(f"unknown approval: {approval_id}")
        return _approval(row)


class PostgresScheduler:
    """``Scheduler`` on Postgres; claiming a job deletes it, so it runs only once."""

    def __init__(self, database: PostgresDatabase) -> None:
        self.database = database

    async def schedule(self, at: datetime, job: ScheduledJob) -> None:
        values = {
            **_ref_columns(job.conversation),
            "id": job.id,
            "kind": job.kind.value,
            "run_at": at,
            "due": job.due,
            "payload": job.payload,
        }
        async with self.database.engine.begin() as connection:
            await connection.execute(
                pg_insert(scheduled_jobs)
                .values(**values)
                .on_conflict_do_update(
                    index_elements=["id"],
                    set_={
                        "conversation_key": values["conversation_key"],
                        "channel": values["channel"],
                        "channel_account_id": values["channel_account_id"],
                        "customer_id": values["customer_id"],
                        "inbox_conversation_id": values["inbox_conversation_id"],
                        "kind": values["kind"],
                        "run_at": values["run_at"],
                        "due": values["due"],
                        "payload": values["payload"],
                    },
                )
            )

    async def due(self, now: datetime) -> list[ScheduledJob]:
        async with self.database.engine.begin() as connection:
            rows = (
                (
                    await connection.execute(
                        select(scheduled_jobs)
                        .where(scheduled_jobs.c.run_at <= now)
                        .order_by(scheduled_jobs.c.run_at, scheduled_jobs.c.id)
                        .with_for_update(skip_locked=True)
                    )
                )
                .mappings()
                .all()
            )
            if rows:
                await connection.execute(
                    delete(scheduled_jobs).where(
                        scheduled_jobs.c.id.in_([row["id"] for row in rows])
                    )
                )
        return [_scheduled_job(row) for row in rows]


def _now() -> datetime:
    return datetime.now(UTC)


def _ref_columns(ref: ConversationRef) -> dict[str, Any]:
    return {
        "conversation_key": ref.key,
        "channel": ref.channel.value,
        "channel_account_id": ref.channel_account_id,
        "customer_id": ref.customer_id,
        "inbox_conversation_id": ref.inbox_conversation_id,
    }


def _ref_from_row(row: RowMapping) -> ConversationRef:
    return ConversationRef(
        channel=Channel(str(row["channel"])),
        channel_account_id=str(row["channel_account_id"]),
        customer_id=str(row["customer_id"]),
        inbox_conversation_id=(
            str(row["inbox_conversation_id"]) if row["inbox_conversation_id"] else None
        ),
    )


async def _next_position(connection: AsyncConnection, conversation_key: str) -> int:
    result = await connection.execute(
        select(func.coalesce(func.max(conversation_messages.c.position), 0)).where(
            conversation_messages.c.conversation_key == conversation_key
        )
    )
    return int(result.scalar_one()) + 1


def _conversation(
    row: RowMapping,
    message_rows: Sequence[RowMapping],
) -> Conversation:
    ref = _ref_from_row(row)
    return Conversation(
        ref=ref,
        history=tuple(
            _message_from_row(message["kind"], message["payload"], ref) for message in message_rows
        ),
        updated_at=row["updated_at"],
        status=InboxStatus(str(row["status"])),
    )


def _message_row(message: Message) -> tuple[str, dict[str, Any]]:
    if isinstance(message, OutboundMessage):
        return "outbound", {"text": message.text, "is_template": message.is_template}
    return "inbound", {
        "id": message.id,
        "sender_id": message.sender_id,
        "text": message.text,
        "received_at": message.received_at.isoformat(),
        "attachments": [
            {
                "kind": attachment.kind.value,
                "url": attachment.url,
                "data": attachment.data,
                "transcription": attachment.transcription,
                "description": attachment.description,
            }
            for attachment in message.attachments
        ],
    }


def _message_from_row(kind: str, payload: Any, ref: ConversationRef) -> Message:
    if kind == "outbound":
        return OutboundMessage(
            conversation=ref,
            text=str(payload["text"]),
            is_template=bool(payload.get("is_template", False)),
        )
    attachments = [
        Attachment(
            kind=AttachmentKind(item["kind"]),
            url=item.get("url"),
            data=item.get("data"),
            transcription=item.get("transcription"),
            description=item.get("description"),
        )
        for item in payload.get("attachments") or []
    ]
    return InboundMessage(
        id=str(payload["id"]),
        conversation=ref,
        sender_id=str(payload["sender_id"]),
        text=str(payload["text"]),
        received_at=datetime.fromisoformat(str(payload["received_at"])),
        attachments=attachments,
    )


def _audit_event(row: RowMapping) -> AuditEvent:
    return AuditEvent(
        id=str(row["id"]),
        conversation=_ref_from_row(row),
        type=AuditEventType(str(row["type"])),
        data=dict(row["data"] or {}),
        at=row["at"],
        duration_ms=row["duration_ms"],
    )


def _approval(row: RowMapping) -> Approval:
    return Approval(
        id=str(row["id"]),
        conversation=_ref_from_row(row),
        tool=str(row["tool"]),
        args=dict(row["args"] or {}),
        status=ApprovalStatus(str(row["status"])),
        decided_by=str(row["decided_by"]) if row["decided_by"] else None,
    )


def _scheduled_job(row: RowMapping) -> ScheduledJob:
    return ScheduledJob(
        id=str(row["id"]),
        conversation=_ref_from_row(row),
        kind=JobKind(str(row["kind"])),
        due=row["due"],
        payload=dict(row["payload"] or {}),
    )


__all__ = [
    "PostgresApprovalStore",
    "PostgresAuditLog",
    "PostgresConversationStore",
    "PostgresDatabase",
    "PostgresScheduler",
    "metadata",
]
