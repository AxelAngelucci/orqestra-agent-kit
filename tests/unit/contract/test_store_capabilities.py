"""Conformance check for the optional capabilities of the store ports.

``AuditLog`` and ``ConversationStore`` declare two capabilities that not every
deployment can honour:

* ``delete_older_than(cutoff)`` — the retention duty (``guardrails/data/retention.py``);
* ``read_since(moment)`` — the read side ``/health`` and the handoff review need.

They are *optional*: a sink that keeps no durable data (an in-test double) may leave
them out. Every adapter test calls :func:`check_optional_retention` and
:func:`check_optional_read_since` so the capability is verified the same way the
required operations are (see ``tests/contract/suite.py``).
"""

from __future__ import annotations

import inspect
from datetime import UTC, datetime
from typing import Any

from agent_kit.adapters.store.memory import MemoryAuditLog, MemoryConversationStore
from agent_kit.domain import AuditEvent, AuditEventType, Channel, ConversationRef

NOW = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)


def make_ref(customer_id: str = "cust-capabilities") -> ConversationRef:
    """A conversation reference for the capability checks."""
    return ConversationRef(
        channel=Channel.WHATSAPP,
        channel_account_id="acct-capabilities",
        customer_id=customer_id,
    )


def event(event_id: str, ref: ConversationRef, *, at: datetime) -> AuditEvent:
    """An audit event of a known shape, recorded at ``at``."""
    return AuditEvent(
        id=event_id,
        conversation=ref,
        type=AuditEventType.MESSAGE,
        data={"direction": "in", "text": event_id},
        at=at,
    )


async def _resolve(value: Any) -> Any:
    """Await ``value`` when it is awaitable, so adapters may be sync or async."""
    if inspect.isawaitable(value):
        return await value
    return value


async def check_optional_retention(sink: object, *, cutoff: datetime) -> int | None:
    """Call ``delete_older_than`` when the adapter exposes it and assert its contract.

    Returns the reported count, or ``None`` when the adapter leaves the capability out
    (a valid answer for a sink with nothing durable to prune).
    """
    delete = getattr(sink, "delete_older_than", None)
    if not callable(delete):
        return None
    result = await _resolve(delete(cutoff))
    assert isinstance(result, int), "delete_older_than must return an int"
    assert result >= 0, "delete_older_than must return a count, not a negative number"
    return result


async def check_optional_read_since(
    sink: object,
    *,
    moment: datetime,
    expected_ids: tuple[str, ...],
) -> list[AuditEvent] | None:
    """Call ``read_since`` when the adapter exposes it and assert its contract.

    ``expected_ids`` is what the adapter must return for ``moment`` (ordering included).
    Returns the events, or ``None`` when the adapter does not implement the reader.
    """
    reader = getattr(sink, "read_since", None)
    if not callable(reader):
        return None
    result = await _resolve(reader(moment))
    events = list(result)
    assert [audit_event.id for audit_event in events] == list(expected_ids)
    assert all(audit_event.at >= moment for audit_event in events)
    return events


class _PlainSink:
    """A sink that leaves both optional capabilities out."""


async def test_a_sink_without_the_capabilities_is_reported_as_not_supported() -> None:
    sink = _PlainSink()

    assert await check_optional_retention(sink, cutoff=NOW) is None
    assert await check_optional_read_since(sink, moment=NOW, expected_ids=()) is None


async def test_the_memory_adapters_expose_both_capabilities() -> None:
    assert callable(getattr(MemoryAuditLog(), "delete_older_than", None))
    assert callable(getattr(MemoryAuditLog(), "read_since", None))
    assert callable(getattr(MemoryConversationStore(), "delete_older_than", None))
