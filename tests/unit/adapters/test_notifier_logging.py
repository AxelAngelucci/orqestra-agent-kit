"""Tests for the logging notifier (audit log + log output)."""

from __future__ import annotations

import logging

import pytest
from tests.contract import suite as conformance

from agent_kit.adapters.notifier.logging import LoggingNotifier
from agent_kit.adapters.store.memory import MemoryAuditLog
from agent_kit.domain import AuditEventType, Channel
from agent_kit.ports import Notifier


def test_logging_notifier_satisfies_the_notifier_port() -> None:
    assert isinstance(LoggingNotifier(), Notifier)


async def test_logging_notifier_conformance() -> None:
    await conformance.check_notifier(LoggingNotifier())


async def test_logging_notifier_records_the_notification_in_the_audit_log() -> None:
    audit = MemoryAuditLog()
    notifier = LoggingNotifier(audit)

    await conformance.check_notifier(notifier)

    assert len(audit.events) == 2
    first, second = audit.events
    assert first.type is AuditEventType.HANDOFF
    assert first.conversation.customer_id == "+15550001111"
    assert first.conversation.channel is Channel.SMS
    assert first.data == {"recipient": "+15550001111", "text": "New handoff waiting", "link": None}
    assert second.data["link"] == "https://inbox.example/1"


async def test_logging_notifier_writes_the_notification_to_the_log(
    caplog: pytest.LogCaptureFixture,
) -> None:
    notifier = LoggingNotifier()
    caplog.set_level(logging.INFO, logger="agent_kit.adapters.notifier.logging")

    await notifier.notify("ops@example.com", "New handoff", link="https://inbox.example/1")

    assert "ops@example.com" in caplog.text
    assert "New handoff" in caplog.text
    assert "https://inbox.example/1" in caplog.text


async def test_logging_notifier_keeps_working_without_an_audit_log() -> None:
    notifier = LoggingNotifier(audit=None, channel=Channel.EMAIL)

    assert await notifier.notify("ops@example.com", "DB unreachable") is None


async def test_logging_notifier_identifies_every_notification() -> None:
    audit = MemoryAuditLog()
    notifier = LoggingNotifier(audit)

    await notifier.notify("ops@example.com", "first")
    await notifier.notify("ops@example.com", "second")

    ids = [event.id for event in audit.events]
    assert len(set(ids)) == 2
