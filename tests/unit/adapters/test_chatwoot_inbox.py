"""Chatwoot inbox adapter: status cycle, private notes, labels and handoff."""

from __future__ import annotations

import json

import httpx
import respx
from tests.contract import suite as conformance

from agent_kit.adapters.inbox.chatwoot.client import ChatwootClient
from agent_kit.adapters.inbox.chatwoot.inbox import ChatwootInbox
from agent_kit.adapters.inbox.chatwoot.refs import DefaultRefResolver
from agent_kit.domain import Channel, ConversationRef, HandoffSummary, InboxStatus

BASE_URL = "https://chatwoot.example.com"
ACCOUNT_ID = 1
API_TOKEN = "api-token-123"
PREFIX = f"{BASE_URL}/api/v1/accounts/{ACCOUNT_ID}"


def make_ref() -> ConversationRef:
    return ConversationRef(
        channel=Channel.WHATSAPP,
        channel_account_id="inbox-3",
        customer_id="+15550001111",
        inbox_conversation_id="42",
    )


def make_inbox(*, mention: str | None = "admins") -> ChatwootInbox:
    client = ChatwootClient(BASE_URL, API_TOKEN, ACCOUNT_ID, http=httpx.AsyncClient())
    return ChatwootInbox(client, DefaultRefResolver(channel_account_id="inbox-3"), mention=mention)


async def test_set_status_toggles_the_conversation() -> None:
    inbox = make_inbox()
    with respx.mock(base_url=BASE_URL) as mock:
        route = mock.post(f"{PREFIX}/conversations/42/toggle_status").respond(
            200, json={"payload": {"success": True, "current_status": "open"}}
        )

        assert await inbox.set_status(make_ref(), InboxStatus.OPEN) is None
        assert await inbox.set_status(make_ref(), InboxStatus.PENDING) is None

    assert [json.loads(call.request.content)["status"] for call in route.calls] == [
        "open",
        "pending",
    ]
    await inbox.client.aclose()


async def test_add_private_note_posts_a_private_message() -> None:
    inbox = make_inbox()
    with respx.mock(base_url=BASE_URL) as mock:
        route = mock.post(f"{PREFIX}/conversations/42/messages").respond(200, json={"id": 900})

        assert await inbox.add_private_note(make_ref(), "internal context") is None

    body = json.loads(route.calls.last.request.content)
    assert body == {"content": "internal context", "message_type": "outgoing", "private": True}
    await inbox.client.aclose()


async def test_add_labels_posts_the_labels() -> None:
    inbox = make_inbox()
    with respx.mock(base_url=BASE_URL) as mock:
        route = mock.post(f"{PREFIX}/conversations/42/labels").respond(200, json={"payload": []})

        assert await inbox.add_labels(make_ref(), ["handoff", "hot-lead"]) is None

    assert json.loads(route.calls.last.request.content) == {"labels": ["handoff", "hot-lead"]}
    await inbox.client.aclose()


async def test_notify_human_posts_a_private_summary_with_mention_and_link() -> None:
    inbox = make_inbox(mention="sales-team")
    summary = conformance.make_handoff_summary()
    with respx.mock(base_url=BASE_URL) as mock:
        notes = mock.post(f"{PREFIX}/conversations/42/messages").respond(200, json={"id": 900})
        labels = mock.post(f"{PREFIX}/conversations/42/labels").respond(200, json={"payload": []})

        assert await inbox.notify_human(make_ref(), summary) is None

    note = json.loads(notes.calls.last.request.content)
    assert note["private"] is True
    assert note["content"].startswith("Handoff needed")
    assert f"Who: {summary.who}" in note["content"]
    assert f"Wants: {summary.wants}" in note["content"]
    assert f"Stage and score: {summary.stage_and_score}" in note["content"]
    assert "Offered: sedan" in note["content"]
    assert "Requested: weekend slot" in note["content"]
    assert f"Suggested next step: {summary.suggested_next_step}" in note["content"]
    assert f"{BASE_URL}/app/accounts/{ACCOUNT_ID}/conversations/42" in note["content"]
    assert "@sales-team" in note["content"]
    # Handoff labels travel with the notification so the inbox filter works.
    assert json.loads(labels.calls.last.request.content) == {"labels": ["hot-lead"]}
    await inbox.client.aclose()


async def test_notify_human_without_mention_or_labels_only_posts_the_note() -> None:
    inbox = make_inbox(mention=None)
    summary = HandoffSummary(
        who="Ada",
        wants="a test drive",
        stage_and_score="qualified / 85",
    )
    with respx.mock(base_url=BASE_URL, assert_all_called=False) as mock:
        notes = mock.post(f"{PREFIX}/conversations/42/messages").respond(200, json={"id": 900})
        labels = mock.post(f"{PREFIX}/conversations/42/labels").respond(200, json={"payload": []})

        await inbox.notify_human(make_ref(), summary)

    assert "@" not in json.loads(notes.calls.last.request.content)["content"]
    assert labels.call_count == 0
    await inbox.client.aclose()


async def test_a_ref_without_a_chatwoot_conversation_id_is_rejected() -> None:
    inbox = make_inbox()
    ref = ConversationRef(
        channel=Channel.WHATSAPP, channel_account_id="inbox-3", customer_id="+15550001111"
    )

    try:
        await inbox.set_status(ref, InboxStatus.OPEN)
    except LookupError as error:
        assert ref.key in str(error)
    else:  # pragma: no cover - the assertion below is the real failure
        raise AssertionError("a ref without an inbox conversation id must raise LookupError")
    await inbox.client.aclose()


async def test_inbox_conformance() -> None:
    inbox = make_inbox()
    with respx.mock(base_url=BASE_URL) as mock:
        mock.post(f"{PREFIX}/conversations/42/toggle_status").respond(
            200, json={"payload": {"success": True}}
        )
        mock.post(f"{PREFIX}/conversations/42/messages").respond(200, json={"id": 900})
        mock.post(f"{PREFIX}/conversations/42/labels").respond(200, json={"payload": []})

        await conformance.check_inbox(inbox, make_ref())

        assert mock.calls.call_count == 7

    await inbox.client.aclose()
