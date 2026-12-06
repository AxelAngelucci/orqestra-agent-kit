"""In-memory queue: debounce window, per-conversation batches and in-flight claims."""

from __future__ import annotations

from tests.contract import suite as conformance

from agent_kit.adapters.queue.memory import MemoryQueue
from agent_kit.domain import Channel, ConversationRef

NOW = conformance.NOW


def make_ref(customer_id: str) -> ConversationRef:
    return ConversationRef(
        channel=Channel.WHATSAPP, channel_account_id="acct-queue", customer_id=customer_id
    )


def make_inbound(ref: ConversationRef, message_id: str):  # type: ignore[no-untyped-def]
    return conformance.make_inbound(ref, message_id)


async def test_queue_conformance() -> None:
    queue = MemoryQueue(debounce_seconds=0.0, batch_size=20)

    await conformance.check_queue(queue, [make_ref("cust-queue-1"), make_ref("cust-queue-2")])


async def test_batch_waits_for_the_debounce_window() -> None:
    clock = [1000.0]
    queue = MemoryQueue(debounce_seconds=8.0, batch_size=20, clock=lambda: clock[0])
    ref = make_ref("cust-debounce")

    await queue.enqueue(ref, make_inbound(ref, "debounce-1"))

    assert await queue.dequeue_batch() == []

    clock[0] += 7.9
    assert await queue.dequeue_batch() == []

    clock[0] += 0.1
    batch = await queue.dequeue_batch()
    assert [(ref.key, [message.id for message in messages]) for ref, messages in batch] == [
        (ref.key, ["debounce-1"])
    ]


async def test_debounce_window_starts_with_the_oldest_pending_message() -> None:
    clock = [0.0]
    queue = MemoryQueue(debounce_seconds=10.0, batch_size=20, clock=lambda: clock[0])
    ref = make_ref("cust-window")

    await queue.enqueue(ref, make_inbound(ref, "window-1"))
    clock[0] += 5.0
    await queue.enqueue(ref, make_inbound(ref, "window-2"))
    clock[0] += 5.0

    batch = await queue.dequeue_batch()

    assert [message.id for _, messages in batch for message in messages] == [
        "window-1",
        "window-2",
    ]


async def test_batch_is_capped_without_dropping_messages() -> None:
    queue = MemoryQueue(debounce_seconds=0.0, batch_size=2)
    first, second = make_ref("cust-cap-1"), make_ref("cust-cap-2")
    await queue.enqueue(first, make_inbound(first, "cap-1"))
    await queue.enqueue(first, make_inbound(first, "cap-2"))
    await queue.enqueue(first, make_inbound(first, "cap-3"))
    await queue.enqueue(second, make_inbound(second, "cap-4"))

    first_batch = await queue.dequeue_batch()
    second_batch = await queue.dequeue_batch()
    third_batch = await queue.dequeue_batch()
    await queue.ack(first)
    leftover = await queue.dequeue_batch()

    assert [(ref.key, [message.id for message in items]) for ref, items in first_batch] == [
        (first.key, ["cap-1", "cap-2"])
    ]
    assert [(ref.key, [message.id for message in items]) for ref, items in second_batch] == [
        (second.key, ["cap-4"])
    ]
    assert third_batch == [], "the capped conversation is in flight, its tail waits"
    assert [(ref.key, [message.id for message in items]) for ref, items in leftover] == [
        (first.key, ["cap-3"])
    ]


async def test_a_conversation_in_flight_is_not_handed_out_twice() -> None:
    queue = MemoryQueue(debounce_seconds=0.0, batch_size=20)
    ref = make_ref("cust-in-flight")
    await queue.enqueue(ref, make_inbound(ref, "flight-1"))

    first = await queue.dequeue_batch()
    assert [message.id for _, items in first for message in items] == ["flight-1"]

    await queue.enqueue(ref, make_inbound(ref, "flight-2"))
    assert await queue.dequeue_batch() == [], (
        "the conversation is still claimed by the first worker"
    )

    await queue.ack(ref)
    second = await queue.dequeue_batch()
    assert [message.id for _, items in second for message in items] == ["flight-2"]


async def test_requeue_restores_messages_at_the_front_and_restarts_the_window() -> None:
    clock = [0.0]
    queue = MemoryQueue(debounce_seconds=10.0, batch_size=20, clock=lambda: clock[0])
    ref = make_ref("cust-requeue")
    first = make_inbound(ref, "requeue-1")

    await queue.enqueue(ref, first)
    clock[0] += 10.0
    claimed = await queue.dequeue_batch()
    assert [message.id for _, items in claimed for message in items] == ["requeue-1"]

    await queue.requeue(ref, [first])
    assert await queue.dequeue_batch() == [], "requeued messages wait for the debounce window again"

    await queue.enqueue(ref, make_inbound(ref, "requeue-2"))
    clock[0] += 10.0
    redelivered = await queue.dequeue_batch()
    assert [message.id for _, items in redelivered for message in items] == [
        "requeue-1",
        "requeue-2",
    ], "requeued messages keep their order in front of the new ones"


async def test_ack_of_an_unknown_conversation_is_a_noop() -> None:
    queue = MemoryQueue(debounce_seconds=0.0, batch_size=20)
    ref = make_ref("cust-noop")

    assert await queue.ack(ref) is None
    assert await queue.requeue(ref, []) is None
    assert await queue.dequeue_batch() == []
