"""Structural and integration tests for the Postgres stores.

The structural tests run everywhere: they prove the schema is declared, that the
DDL compiles for PostgreSQL and that every adapter satisfies its port without a
database. The integration tests run only when ``TEST_POSTGRES_DSN`` is set (see
``deploy/docker-compose.yml`` for a local Postgres).
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete, update
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateTable
from tests.contract import suite as conformance
from tests.unit.contract.test_store_capabilities import (
    check_optional_read_since,
    check_optional_retention,
    event,
)

from agent_kit.adapters.store.postgres import (
    PostgresApprovalStore,
    PostgresAuditLog,
    PostgresConversationStore,
    PostgresDatabase,
    PostgresScheduler,
    approvals,
    audit_events,
    conversation_messages,
    conversations,
    metadata,
    scheduled_jobs,
)
from agent_kit.domain import AuditEvent, AuditEventType, ConversationRef
from agent_kit.ports import ApprovalStore, AuditLog, ConversationStore, Scheduler

TEST_DSN = os.environ.get("TEST_POSTGRES_DSN", "")
requires_postgres = pytest.mark.skipif(not TEST_DSN, reason="TEST_POSTGRES_DSN is not set")

NOW = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
OLD = NOW - timedelta(days=400)


def test_postgres_adapters_satisfy_their_ports() -> None:
    database = PostgresDatabase("postgresql+asyncpg://agent_kit:agent_kit@localhost:5432/agent_kit")

    assert isinstance(PostgresConversationStore(database), ConversationStore)
    assert isinstance(PostgresAuditLog(database), AuditLog)
    assert isinstance(PostgresApprovalStore(database), ApprovalStore)
    assert isinstance(PostgresScheduler(database), Scheduler)


def test_postgres_adapters_share_one_engine() -> None:
    database = PostgresDatabase("postgresql+asyncpg://agent_kit:agent_kit@localhost:5432/agent_kit")

    store = PostgresConversationStore(database)
    scheduler = PostgresScheduler(database)

    assert store.database.engine is database.engine
    assert scheduler.database.engine is database.engine


def test_postgres_schema_declares_every_table() -> None:
    assert set(metadata.tables) == {
        "conversations",
        "conversation_messages",
        "audit_events",
        "approvals",
        "scheduled_jobs",
    }


def test_postgres_ddl_compiles() -> None:
    dialect = postgresql.dialect()

    for table in metadata.tables.values():
        ddl = str(CreateTable(table).compile(dialect=dialect))

        assert "CREATE TABLE" in ddl
        assert table.name in ddl


#: Marker shared by every row this test run creates, so the cleanup below only
#: removes the rows these tests wrote (the database may host other suites).
RUN_TAG = uuid.uuid4().hex


@pytest.fixture()
async def database() -> AsyncIterator[PostgresDatabase]:
    db = PostgresDatabase(TEST_DSN)
    await db.create_tables()
    await db.create_tables()  # idempotent: the worker and the API both call it
    yield db
    pattern = f"%{RUN_TAG}%"
    async with db.engine.begin() as connection:
        await connection.execute(
            delete(conversation_messages).where(
                conversation_messages.c.conversation_key.like(pattern)
            )
        )
        await connection.execute(
            delete(conversations).where(conversations.c.conversation_key.like(pattern))
        )
        for table in (audit_events, approvals, scheduled_jobs):
            await connection.execute(delete(table).where(table.c.customer_id.like(pattern)))
    await db.dispose()


def _ref() -> ConversationRef:
    """A conversation nobody else uses, tagged so the cleanup can find it."""
    suffix = uuid.uuid4().hex
    return conformance.make_ref(
        channel_account_id=f"acct-{RUN_TAG}-{suffix}",
        customer_id=f"cust-{RUN_TAG}-{suffix}",
    )


@requires_postgres
async def test_conversation_store_conformance(database: PostgresDatabase) -> None:
    await conformance.check_conversation_store(PostgresConversationStore(database), _ref())


@requires_postgres
async def test_audit_log_conformance(database: PostgresDatabase) -> None:
    ref = _ref()
    log = PostgresAuditLog(database)

    await conformance.check_audit_log(log, ref)

    events = await log.for_conversation(ref)
    assert len(events) == len(list(AuditEventType))
    errors = await log.for_conversation(ref, event_type=AuditEventType.ERROR)
    assert [event.type for event in errors] == [AuditEventType.ERROR]


@requires_postgres
async def test_approval_store_conformance(database: PostgresDatabase) -> None:
    await conformance.check_approval_store(
        PostgresApprovalStore(database),
        _ref(),
        approval_id=f"approval-{uuid.uuid4().hex}",
    )


@requires_postgres
async def test_scheduler_conformance(database: PostgresDatabase) -> None:
    scheduler = PostgresScheduler(database)

    await conformance.check_scheduler(scheduler, _ref())

    assert await scheduler.due(conformance.NOW) == [], "claimed jobs are deleted"


@requires_postgres
async def test_audit_log_deletes_only_the_events_older_than_the_cutoff(
    database: PostgresDatabase,
) -> None:
    ref = _ref()
    log = PostgresAuditLog(database)
    await log.record(event(f"audit-old-{RUN_TAG}", ref, at=OLD))
    await log.record(event(f"audit-new-{RUN_TAG}", ref, at=NOW))

    deleted = await check_optional_retention(log, cutoff=NOW - timedelta(days=365))

    assert deleted == 1
    remaining = await log.for_conversation(ref)
    assert [audit_event.id for audit_event in remaining] == [f"audit-new-{RUN_TAG}"]


@requires_postgres
async def test_audit_log_reads_the_events_since_a_moment(database: PostgresDatabase) -> None:
    ref = _ref()
    log = PostgresAuditLog(database)
    await log.record(event(f"audit-old-{RUN_TAG}", ref, at=OLD))
    await log.record(event(f"audit-new-{RUN_TAG}", ref, at=NOW))
    await log.record(
        AuditEvent(
            id=f"audit-error-{RUN_TAG}",
            conversation=ref,
            type=AuditEventType.ERROR,
            data={"error": "boom"},
            at=NOW,
        )
    )

    events = await check_optional_read_since(
        log,
        moment=NOW,
        expected_ids=(f"audit-error-{RUN_TAG}", f"audit-new-{RUN_TAG}"),
    )
    errors = await log.read_since(NOW, event_type=AuditEventType.ERROR)

    assert events is not None
    assert [audit_event.id for audit_event in errors] == [f"audit-error-{RUN_TAG}"]


@requires_postgres
async def test_conversation_store_deletes_only_the_old_transcripts(
    database: PostgresDatabase,
) -> None:
    store = PostgresConversationStore(database)
    old, new = _ref(), _ref()
    await store.append_history(old, [conformance.make_inbound(old, "old-1")])
    await store.append_history(new, [conformance.make_inbound(new, "new-1")])
    async with database.engine.begin() as connection:
        await connection.execute(
            update(conversations)
            .where(conversations.c.conversation_key == old.key)
            .values(updated_at=OLD)
        )

    deleted = await check_optional_retention(store, cutoff=NOW - timedelta(days=365))

    assert deleted == 1
    assert await store.get(old) is None
    stored_new = await store.get(new)
    assert stored_new is not None
    assert [message.id for message in stored_new.history] == ["new-1"]
