"""Reusable port conformance suite.

Every adapter test imports these ``check_*`` functions and runs them against the
adapter under test, with adapter-specific fixtures (payloads, seeded catalogues,
conversation references). The functions are plain async callables: wrap each one
in your own ``async def test_...`` function so failures are reported per port.

Rules the suite assumes about the adapter:

* storage starts empty for the identifiers passed in (use unique ids per test);
* ``LookupError`` is raised for unknown ids/keys;
* ``ack`` drops the in-flight batch of a conversation and ``requeue`` puts
  messages back so a later ``dequeue_batch`` returns them again;
* ``Scheduler.due`` claims jobs (each job is returned at most once).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

import pytest

from agent_kit.domain import (
    Approval,
    ApprovalStatus,
    Attachment,
    AttachmentKind,
    AuditEvent,
    AuditEventType,
    Channel,
    Contact,
    ConversationRef,
    HandoffSummary,
    InboundMessage,
    InboxStatus,
    JobKind,
    LeadCriteria,
    LeadQualification,
    QuoteDraft,
    ScheduledJob,
)

NOW = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)


def make_ref(
    channel: Channel = Channel.WHATSAPP,
    *,
    customer_id: str = "cust-conformance",
    channel_account_id: str = "acct-conformance",
) -> ConversationRef:
    """Build a conversation reference for the suite (adapters may override it)."""
    return ConversationRef(
        channel=channel,
        channel_account_id=channel_account_id,
        customer_id=customer_id,
    )


def make_inbound(ref: ConversationRef, message_id: str, text: str | None = None) -> InboundMessage:
    """Build an inbound message belonging to ``ref``."""
    return InboundMessage(
        id=message_id,
        conversation=ref,
        sender_id=ref.customer_id,
        text=text if text is not None else f"message {message_id}",
        received_at=NOW,
    )


def make_contact(**overrides: object) -> Contact:
    """Build a contact with both a phone and an email so lookups are exercised."""
    values: dict[str, object] = {
        "name": "Ada Lovelace",
        "phone": "+15550001111",
        "email": "ada@example.com",
        "stage": "new",
        "labels": ["inbound"],
    }
    values.update(overrides)
    return Contact(**values)  # type: ignore[arg-type]


async def check_channel_gateway(
    gateway: object,
    *,
    inbound_payload: bytes,
    inbound_headers: dict[str, str],
    channel: Channel,
) -> None:
    """Verify ``parse_inbound``/``send``/``channel`` of a ``ChannelGateway``.

    ``inbound_payload`` must be a *new customer message* in the adapter's wire
    format; the suite asserts the parsed message is well formed and belongs to
    ``channel``.
    """
    from agent_kit.ports import ChannelGateway

    assert isinstance(gateway, ChannelGateway)
    assert gateway.channel is channel

    message = await gateway.parse_inbound(inbound_payload, inbound_headers)

    assert message is not None, "a customer message payload must parse into an InboundMessage"
    assert message.id, "InboundMessage.id is required"
    assert message.text, "InboundMessage.text is required"
    assert message.received_at is not None
    assert message.conversation.channel is channel
    assert message.conversation.customer_id, "customer_id is required to route the conversation"

    result = await gateway.send(message.conversation, "conformance ping")

    assert result is None, "send() must return None"


async def check_inbox(inbox: object, ref: ConversationRef) -> None:
    """Verify the Chatwoot-like status cycle, private notes, labels and handoff."""
    from agent_kit.ports import Inbox

    assert isinstance(inbox, Inbox)

    assert await inbox.set_status(ref, InboxStatus.OPEN) is None
    assert await inbox.set_status(ref, InboxStatus.PENDING) is None
    assert await inbox.add_private_note(ref, "conformance note") is None
    assert await inbox.add_labels(ref, ["handoff", "hot-lead"]) is None
    assert await inbox.add_labels(ref, ["hot-lead"]) is None
    assert await inbox.notify_human(ref, make_handoff_summary()) is None


async def check_crm(crm: object, contact: Contact | None = None) -> None:
    """Verify contact lookup, upsert, stage, notes and next step on a ``CRM``."""
    from agent_kit.ports import CRM

    assert isinstance(crm, CRM)
    contact = contact if contact is not None else make_contact()

    assert await crm.find_contact(contact.phone or "") is None, "fresh storage must be empty"

    created = await crm.upsert_contact(contact)

    assert created.id, "upsert_contact must assign an id"
    found = await crm.find_contact(contact.phone or "")
    assert found is not None, "contact must be findable by phone after upsert"
    assert found.id == created.id

    if contact.email:
        by_email = await crm.find_contact(contact.email)
        assert by_email is not None, "contact must be findable by email after upsert"
        assert by_email.id == created.id

    renamed = make_contact(name="Ada Lovelace Byron", id=created.id)
    await crm.upsert_contact(renamed)
    updated = await crm.find_contact(contact.phone or "")
    assert updated is not None
    assert updated.name == "Ada Lovelace Byron", "upsert with an id must update the contact"
    assert updated.id == created.id, "upsert must preserve the contact id"

    assert await crm.set_stage(created.id, "qualified") is None
    staged = await crm.find_contact(contact.phone or "")
    assert staged is not None
    assert staged.stage == "qualified"

    assert await crm.add_note(created.id, "Called about the SUV.") is None
    assert await crm.set_next_step(created.id, "call back", NOW + timedelta(days=1)) is None
    assert await crm.set_next_step(created.id, "send brochure") is None

    with pytest.raises(LookupError):
        await crm.set_stage("unknown-contact-id", "lost")


async def check_erp(
    erp: object,
    *,
    product: str = "sedan",
    order_id: str = "order-1",
    customer_id: str = "cust-1",
    quote_draft: QuoteDraft | None = None,
) -> None:
    """Verify stock/price/order/balance reads and quote/order creation on an ``ERP``."""
    from agent_kit.ports import ERP

    assert isinstance(erp, ERP)

    level = await erp.stock(product)
    assert level.product == product
    assert isinstance(level.quantity, int)
    assert level.available is (level.quantity > 0)

    priced = await erp.price(product)
    assert priced.product == product
    assert priced.amount > 0
    assert priced.currency

    order = await erp.order_status(order_id)
    assert order.order_id == order_id
    assert order.status

    balance = await erp.balance(customer_id)
    assert balance.amount is not None
    assert balance.currency

    draft = (
        quote_draft
        if quote_draft is not None
        else QuoteDraft(
            product=product, quantity=2, customer_id=customer_id, notes="conformance quote"
        )
    )
    quote = await erp.create_quote(draft)
    assert quote.id
    assert quote.draft.product == draft.product
    assert quote.draft.quantity == draft.quantity

    created = await erp.create_order(draft)
    assert created.id
    assert created.product == draft.product
    assert created.quantity == draft.quantity

    with pytest.raises(LookupError):
        await erp.stock("unknown-product")


async def check_calendar(
    calendar: object,
    *,
    service: str = "oil change",
    start: datetime = NOW,
    end: datetime = NOW + timedelta(hours=3),
) -> None:
    """Verify availability, reservation, reschedule and cancellation on a ``Calendar``."""
    from agent_kit.ports import Calendar

    assert isinstance(calendar, Calendar)

    free = await calendar.free_slots(service, start, end)
    assert len(free) >= 2, "provide a window with at least two free slots"
    assert all(slot.service == service for slot in free)
    assert all(start <= slot.start < slot.end <= end for slot in free)
    assert [slot.start for slot in free] == sorted(slot.start for slot in free), (
        "free_slots must be ordered by start time"
    )

    contact = make_contact()
    booking = await calendar.reserve(free[0], contact)
    assert booking.id
    assert booking.slot == free[0]
    assert booking.contact_id is None or booking.contact_id == contact.id

    after_reserve = await calendar.free_slots(service, start, end)
    assert all(slot.start != free[0].start for slot in after_reserve), (
        "a reserved slot must no longer be free"
    )

    await calendar.reschedule(booking.id, free[1])
    after_reschedule = await calendar.free_slots(service, start, end)
    assert all(slot.start != free[1].start for slot in after_reschedule)
    assert any(slot.start == free[0].start for slot in after_reschedule), (
        "reschedule must release the previous slot"
    )

    await calendar.cancel(booking.id)
    after_cancel = await calendar.free_slots(service, start, end)
    assert any(slot.start == free[1].start for slot in after_cancel), (
        "cancel must release the booked slot"
    )

    with pytest.raises(LookupError):
        await calendar.cancel("unknown-booking-id")


async def check_knowledge_base(
    kb: object,
    *,
    query: str = "garantia",
    k: int = 2,
    expected_min_results: int = 1,
) -> None:
    """Verify that ``search`` returns bounded, well-formed snippets."""
    from agent_kit.ports import KnowledgeBase

    assert isinstance(kb, KnowledgeBase)

    snippets = await kb.search(query, k=k)

    assert isinstance(snippets, list)
    assert len(snippets) <= k, "search must respect k"
    assert len(snippets) >= expected_min_results, f"expected at least one snippet for {query!r}"
    assert all(snippet.text.strip() for snippet in snippets)


async def check_conversation_store(store: object, ref: ConversationRef) -> None:
    """Verify per-customer conversation memory (get/upsert/append/list)."""
    from agent_kit.ports import ConversationStore

    assert isinstance(store, ConversationStore)

    assert await store.get(ref) is None, "fresh storage must be empty"

    created = await store.upsert(ref)
    assert created.ref.key == ref.key
    assert await store.get(ref) == created

    first = make_inbound(ref, "store-1")
    second = make_inbound(ref, "store-2")
    await store.append_history(ref, [first, second])

    stored = await store.get(ref)
    assert stored is not None
    assert [message.id for message in stored.history] == ["store-1", "store-2"]

    await store.append_history(ref, [make_inbound(ref, "store-3")])
    updated = await store.get(ref)
    assert updated is not None
    assert [message.id for message in updated.history] == ["store-1", "store-2", "store-3"]

    listed = await store.list_conversations()
    assert ref.key in {conversation.ref.key for conversation in listed}

    await store.set_status(ref, InboxStatus.OPEN)
    opened = await store.get(ref)
    assert opened is not None and opened.status is InboxStatus.OPEN
    assert [message.id for message in opened.history] == ["store-1", "store-2", "store-3"], (
        "set_status must keep the transcript"
    )
    await store.set_status(ref, InboxStatus.PENDING)
    returned = await store.get(ref)
    assert returned is not None and returned.status is InboxStatus.PENDING


async def check_queue(queue: object, refs: Sequence[ConversationRef]) -> None:
    """Verify enqueue/dequeue_batch grouping, ack and requeue on a ``Queue``."""
    from agent_kit.ports import Queue

    assert isinstance(queue, Queue)
    assert len(refs) >= 2, "provide at least two distinct conversations"

    first, second = refs[0], refs[1]
    messages = [make_inbound(first, "queue-1"), make_inbound(first, "queue-2")]
    other = make_inbound(second, "queue-3")

    for message in messages:
        await queue.enqueue(first, message)
    await queue.enqueue(second, other)

    batch = await queue.dequeue_batch()

    assert isinstance(batch, list)
    grouped = {ref.key: [message.id for message in items] for ref, items in batch}
    assert set(grouped) == {first.key, second.key}, "one entry per conversation"
    assert grouped[first.key] == ["queue-1", "queue-2"], "per-conversation order is preserved"
    assert grouped[second.key] == ["queue-3"]

    assert await queue.dequeue_batch() == [], "an empty queue returns no batch"

    await queue.ack(first)
    await queue.requeue(first, messages)

    redelivered = await queue.dequeue_batch()
    assert {ref.key for ref, _ in redelivered} == {first.key}, (
        "ack must drop in-flight messages for the conversation; requeue must restore them"
    )
    restored = dict((ref.key, items) for ref, items in redelivered)[first.key]
    assert [message.id for message in restored] == ["queue-1", "queue-2"]


async def check_audit_log(log: object, ref: ConversationRef) -> None:
    """Verify that an ``AuditLog`` accepts every event type without failing."""
    from agent_kit.ports import AuditLog

    assert isinstance(log, AuditLog)

    for index, event_type in enumerate(AuditEventType):
        event = AuditEvent(
            id=f"audit-{index}",
            conversation=ref,
            type=event_type,
            data={"index": index},
            duration_ms=5,
        )
        assert await log.record(event) is None


async def check_approval_store(
    store: object,
    ref: ConversationRef,
    *,
    approval_id: str = "approval-conformance-1",
) -> None:
    """Verify create/get/decide on an ``ApprovalStore``."""
    from agent_kit.ports import ApprovalStore

    assert isinstance(store, ApprovalStore)

    approval = Approval(
        id=approval_id,
        conversation=ref,
        tool="erp_create_quote",
        args={"product": "sedan", "quantity": 2},
    )
    assert await store.get(approval_id) is None

    created = await store.create(approval)
    assert created.id == approval_id
    assert created.status is ApprovalStatus.PENDING

    loaded = await store.get(approval_id)
    assert loaded is not None
    assert loaded.conversation.key == ref.key
    assert loaded.tool == "erp_create_quote"

    decided = await store.decide(approval_id, "approved", "supervisor")
    assert decided.status is ApprovalStatus.APPROVED
    assert decided.decided_by == "supervisor"

    reloaded = await store.get(approval_id)
    assert reloaded is not None
    assert reloaded.status is ApprovalStatus.APPROVED

    rejected_id = f"{approval_id}-rejected"
    await store.create(
        Approval(id=rejected_id, conversation=ref, tool="crm_set_stage", args={"stage": "won"})
    )
    rejected = await store.decide(rejected_id, "rejected", "supervisor")
    assert rejected.status is ApprovalStatus.REJECTED

    with pytest.raises(LookupError):
        await store.decide("unknown-approval-id", "approved", "supervisor")


async def check_scheduler(scheduler: object, ref: ConversationRef) -> None:
    """Verify scheduling and claiming of due jobs on a ``Scheduler``."""
    from agent_kit.ports import Scheduler

    assert isinstance(scheduler, Scheduler)

    job = ScheduledJob(
        id="job-conformance-1",
        conversation=ref,
        kind=JobKind.FOLLOW_UP,
        due=NOW,
        payload={"step": 1},
    )
    later = ScheduledJob(
        id="job-conformance-2",
        conversation=ref,
        kind=JobKind.REMINDER,
        due=NOW + timedelta(hours=1),
    )

    assert await scheduler.schedule(NOW, job) is None
    assert await scheduler.schedule(NOW + timedelta(hours=1), later) is None

    assert await scheduler.due(NOW - timedelta(minutes=1)) == []
    claimed = await scheduler.due(NOW)
    assert [item.id for item in claimed] == ["job-conformance-1"]

    assert await scheduler.due(NOW) == [], "a claimed job must not be returned twice"
    remaining = await scheduler.due(NOW + timedelta(hours=2))
    assert [item.id for item in remaining] == ["job-conformance-2"]


async def check_notifier(notifier: object) -> None:
    """Verify that ``Notifier.notify`` accepts optional links."""
    from agent_kit.ports import Notifier

    assert isinstance(notifier, Notifier)

    assert await notifier.notify("+15550001111", "New handoff waiting") is None
    assert (
        await notifier.notify("ops@example.com", "New handoff", link="https://inbox.example/1")
        is None
    )


def make_handoff_summary() -> HandoffSummary:
    """Build the handoff summary used by the inbox conformance check."""
    qualification = LeadQualification.from_score(
        intention="test drive",
        criteria=LeadCriteria(need="SUV", budget="30k", urgency="high", decision_maker="yes"),
        score=85,
        suggested_stage="qualified",
    )
    return HandoffSummary(
        who="Ada Lovelace (+15550001111)",
        wants="a weekend test drive",
        stage_and_score=f"{qualification.suggested_stage} / {qualification.score}",
        offered=["sedan"],
        requested=["weekend slot"],
        suggested_next_step="confirm the appointment by phone",
        labels=["hot-lead"],
    )


def make_attachments() -> list[Attachment]:
    """Build one attachment of every kind (helpers for adapter-specific payloads)."""
    return [
        Attachment(kind=AttachmentKind.AUDIO, url="https://cdn.example.com/audio/1.ogg"),
        Attachment(kind=AttachmentKind.IMAGE, url="https://cdn.example.com/images/1.jpg"),
        Attachment(kind=AttachmentKind.FILE, data="ZmlsZQ=="),
    ]
