"""Minimal in-test implementations of every port.

They exist only to prove that the conformance suite runs and that the protocol
shapes are implementable. Production adapters live under
``src/agent_kit/adapters`` and reuse the same suite.
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Literal

from agent_kit.domain import (
    Approval,
    ApprovalStatus,
    AuditEvent,
    Booking,
    BookingStatus,
    Channel,
    Contact,
    Conversation,
    ConversationRef,
    HandoffSummary,
    InboundMessage,
    InboxStatus,
    Message,
    Money,
    Order,
    OrderStatus,
    ProductPrice,
    Quote,
    QuoteDraft,
    ScheduledJob,
    Slot,
    Snippet,
    StockLevel,
)

NOW = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)


def _require[T](items: dict[str, T], key: str, what: str) -> T:
    try:
        return items[key]
    except KeyError:
        raise LookupError(f"unknown {what}: {key}") from None


@dataclass
class MemoryChannelGateway:
    """Parses a JSON payload with ``id/customer_id/sender_id/text`` fields."""

    channel: Channel = Channel.WHATSAPP
    sent: list[tuple[ConversationRef, str]] = field(default_factory=list)

    async def parse_inbound(self, payload: bytes, headers: dict[str, str]) -> InboundMessage | None:
        data = json.loads(payload)
        if not data.get("text"):
            return None
        return InboundMessage(
            id=data["id"],
            conversation=ConversationRef(
                channel=self.channel,
                channel_account_id=data.get("account_id", "acct-1"),
                customer_id=data["customer_id"],
            ),
            sender_id=data["sender_id"],
            text=data["text"],
            received_at=NOW,
        )

    async def send(self, ref: ConversationRef, text: str) -> None:
        self.sent.append((ref, text))


@dataclass
class MemoryInbox:
    statuses: dict[str, InboxStatus] = field(default_factory=dict)
    notes: list[tuple[ConversationRef, str]] = field(default_factory=list)
    labels: dict[str, list[str]] = field(default_factory=dict)
    notifications: list[tuple[ConversationRef, HandoffSummary]] = field(default_factory=list)

    async def set_status(self, ref: ConversationRef, status: InboxStatus) -> None:
        self.statuses[ref.key] = status

    async def add_private_note(self, ref: ConversationRef, text: str) -> None:
        self.notes.append((ref, text))

    async def add_labels(self, ref: ConversationRef, labels: Sequence[str]) -> None:
        current = self.labels.setdefault(ref.key, [])
        current.extend(label for label in labels if label not in current)

    async def notify_human(self, ref: ConversationRef, summary: HandoffSummary) -> None:
        self.notifications.append((ref, summary))


@dataclass
class MemoryCRM:
    contacts: dict[str, Contact] = field(default_factory=dict)
    notes: dict[str, list[str]] = field(default_factory=dict)
    next_steps: dict[str, tuple[str, datetime | None]] = field(default_factory=dict)
    _sequence: int = 0

    async def find_contact(self, phone_or_email: str) -> Contact | None:
        needle = phone_or_email.strip().lower()
        for contact in self.contacts.values():
            if contact.phone and contact.phone.lower() == needle:
                return contact
            if contact.email and contact.email.lower() == needle:
                return contact
        return None

    async def upsert_contact(self, contact: Contact) -> Contact:
        contact_id = contact.id
        if contact_id is None:
            self._sequence += 1
            contact_id = f"contact-{self._sequence}"
        existing = self.contacts.get(contact_id)
        stored = Contact(
            name=contact.name,
            id=contact_id,
            phone=contact.phone,
            email=contact.email,
            stage=existing.stage if existing is not None else contact.stage,
            labels=list(contact.labels),
            attributes=dict(contact.attributes),
        )
        self.contacts[contact_id] = stored
        return stored

    async def set_stage(self, contact_id: str, stage: str) -> None:
        contact = _require(self.contacts, contact_id, "contact")
        self.contacts[contact_id] = dataclasses.replace(contact, stage=stage)

    async def add_note(self, contact_id: str, text: str) -> None:
        _require(self.contacts, contact_id, "contact")
        self.notes.setdefault(contact_id, []).append(text)

    async def set_next_step(self, contact_id: str, step: str, due: datetime | None = None) -> None:
        _require(self.contacts, contact_id, "contact")
        self.next_steps[contact_id] = (step, due)


@dataclass
class MemoryERP:
    stock_levels: dict[str, int] = field(default_factory=lambda: {"sedan": 3})
    prices: dict[str, Decimal] = field(default_factory=lambda: {"sedan": Decimal("15000.00")})
    orders: dict[str, str] = field(default_factory=lambda: {"order-1": "shipped"})
    balances: dict[str, Decimal] = field(default_factory=lambda: {"cust-1": Decimal("500.00")})
    currency: str = "USD"
    quotes: list[Quote] = field(default_factory=list)
    created_orders: list[Order] = field(default_factory=list)

    async def stock(self, product: str) -> StockLevel:
        quantity = _require(self.stock_levels, product, "product")
        return StockLevel(product=product, quantity=quantity, available=quantity > 0)

    async def price(self, product: str) -> ProductPrice:
        amount = _require(self.prices, product, "product")
        return ProductPrice(product=product, amount=amount, currency=self.currency)

    async def order_status(self, order_id: str) -> OrderStatus:
        return OrderStatus(order_id=order_id, status=_require(self.orders, order_id, "order"))

    async def balance(self, customer_id: str) -> Money:
        amount = _require(self.balances, customer_id, "customer")
        return Money(amount=amount, currency=self.currency)

    async def create_quote(self, draft: QuoteDraft) -> Quote:
        quote = Quote(id=f"quote-{len(self.quotes) + 1}", draft=draft)
        self.quotes.append(quote)
        return quote

    async def create_order(self, draft: QuoteDraft) -> Order:
        order = Order(
            id=f"order-{len(self.created_orders) + 101}",
            product=draft.product,
            quantity=draft.quantity,
            customer_id=draft.customer_id,
        )
        self.created_orders.append(order)
        return order


@dataclass
class MemoryCalendar:
    bookings: dict[str, Booking] = field(default_factory=dict)
    _sequence: int = 0

    def _taken(self) -> set[tuple[str, datetime]]:
        return {
            (booking.slot.service, booking.slot.start)
            for booking in self.bookings.values()
            if booking.status is BookingStatus.CONFIRMED
        }

    async def free_slots(self, service: str, start: datetime, end: datetime) -> list[Slot]:
        taken = self._taken()
        slots: list[Slot] = []
        cursor = start
        while cursor + timedelta(hours=1) <= end:
            if (service, cursor) not in taken:
                slots.append(Slot(start=cursor, end=cursor + timedelta(hours=1), service=service))
            cursor += timedelta(hours=1)
        return slots

    async def reserve(self, slot: Slot, contact: Contact) -> Booking:
        self._sequence += 1
        booking = Booking(
            id=f"booking-{self._sequence}",
            slot=slot,
            contact_id=contact.id,
            status=BookingStatus.CONFIRMED,
        )
        self.bookings[booking.id] = booking
        return booking

    async def reschedule(self, booking_id: str, new_slot: Slot) -> None:
        booking = _require(self.bookings, booking_id, "booking")
        self.bookings[booking_id] = Booking(
            id=booking.id,
            slot=new_slot,
            contact_id=booking.contact_id,
            status=BookingStatus.CONFIRMED,
        )

    async def cancel(self, booking_id: str) -> None:
        booking = _require(self.bookings, booking_id, "booking")
        self.bookings[booking_id] = Booking(
            id=booking.id,
            slot=booking.slot,
            contact_id=booking.contact_id,
            status=BookingStatus.CANCELLED,
        )


@dataclass
class MemoryKnowledgeBase:
    snippets: list[Snippet] = field(
        default_factory=lambda: [
            Snippet(id="kb-1", text="La garantia es de 3 anos.", source="manual"),
            Snippet(id="kb-2", text="Atendemos de lunes a viernes.", source="manual"),
        ]
    )

    async def search(self, query: str, k: int = 4) -> list[Snippet]:
        tokens = [token for token in query.lower().split() if token]
        matches = [
            snippet
            for snippet in self.snippets
            if any(token in snippet.text.lower() for token in tokens)
        ]
        return matches[:k]


@dataclass
class MemoryConversationStore:
    conversations: dict[str, Conversation] = field(default_factory=dict)

    async def get(self, ref: ConversationRef) -> Conversation | None:
        return self.conversations.get(ref.key)

    async def upsert(self, ref: ConversationRef) -> Conversation:
        existing = self.conversations.get(ref.key)
        if existing is None:
            existing = Conversation(ref=ref, history=(), updated_at=NOW)
            self.conversations[ref.key] = existing
        return existing

    async def append_history(self, ref: ConversationRef, messages: Sequence[Message]) -> None:
        conversation = await self.upsert(ref)
        self.conversations[ref.key] = replace(
            conversation, history=(*conversation.history, *messages), updated_at=NOW
        )

    async def set_status(self, ref: ConversationRef, status: InboxStatus) -> None:
        conversation = await self.upsert(ref)
        self.conversations[ref.key] = replace(conversation, status=status, updated_at=NOW)

    async def list_conversations(self) -> list[Conversation]:
        return list(self.conversations.values())


@dataclass
class MemoryQueue:
    pending: dict[str, tuple[ConversationRef, list[InboundMessage]]] = field(default_factory=dict)
    in_flight: dict[str, list[InboundMessage]] = field(default_factory=dict)

    async def enqueue(self, ref: ConversationRef, message: InboundMessage) -> None:
        entry = self.pending.get(ref.key)
        if entry is None:
            self.pending[ref.key] = (ref, [message])
        else:
            entry[1].append(message)

    async def dequeue_batch(self) -> list[tuple[ConversationRef, list[InboundMessage]]]:
        batch = list(self.pending.values())
        self.pending.clear()
        for ref, messages in batch:
            self.in_flight.setdefault(ref.key, []).extend(messages)
        return batch

    async def ack(self, ref: ConversationRef) -> None:
        self.in_flight.pop(ref.key, None)

    async def requeue(self, ref: ConversationRef, messages: Sequence[InboundMessage]) -> None:
        restored = list(messages)
        entry = self.pending.get(ref.key)
        if entry is None:
            self.pending[ref.key] = (ref, restored)
        else:
            entry[1][:0] = restored


@dataclass
class MemoryAuditLog:
    events: list[AuditEvent] = field(default_factory=list)

    async def record(self, event: AuditEvent) -> None:
        self.events.append(event)


@dataclass
class MemoryApprovalStore:
    approvals: dict[str, Approval] = field(default_factory=dict)

    async def create(self, approval: Approval) -> Approval:
        self.approvals[approval.id] = approval
        return approval

    async def get(self, approval_id: str) -> Approval | None:
        return self.approvals.get(approval_id)

    async def decide(
        self,
        approval_id: str,
        status: Literal["approved", "rejected"],
        decided_by: str,
    ) -> Approval:
        approval = _require(self.approvals, approval_id, "approval")
        decided = Approval(
            id=approval.id,
            conversation=approval.conversation,
            tool=approval.tool,
            args=approval.args,
            status=ApprovalStatus(status),
            decided_by=decided_by,
        )
        self.approvals[approval_id] = decided
        return decided


@dataclass
class MemoryScheduler:
    scheduled: list[tuple[datetime, ScheduledJob]] = field(default_factory=list)

    async def schedule(self, at: datetime, job: ScheduledJob) -> None:
        self.scheduled.append((at, job))
        self.scheduled.sort(key=lambda item: item[0])

    async def due(self, now: datetime) -> list[ScheduledJob]:
        claimed = [(at, job) for at, job in self.scheduled if at <= now]
        self.scheduled = [(at, job) for at, job in self.scheduled if at > now]
        return [job for _, job in claimed]


@dataclass
class MemoryNotifier:
    notifications: list[tuple[str, str, str | None]] = field(default_factory=list)

    async def notify(self, recipient: str, text: str, link: str | None = None) -> None:
        self.notifications.append((recipient, text, link))
