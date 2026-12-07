"""Unit tests for the FastAPI gateway app."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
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
from tests.unit.adapters.test_channels_whatsapp_meta import (
    APP_SECRET,
    PHONE_NUMBER_ID,
    text_message,
    webhook_body,
)

from agent_kit.adapters.channels.email_imap.gateway import EmailIMAPGateway
from agent_kit.adapters.channels.sms_twilio.gateway import TwilioSMSGateway
from agent_kit.adapters.channels.whatsapp_meta.gateway import MetaWhatsAppGateway
from agent_kit.adapters.inbox.chatwoot.client import ChatwootClient
from agent_kit.adapters.inbox.chatwoot.gateway import ChatwootWhatsAppGateway
from agent_kit.config import Settings
from agent_kit.domain import (
    Approval,
    AuditEvent,
    AuditEventType,
    Channel,
    ConversationRef,
    InboundMessage,
)
from agent_kit.gateway.app import build_app
from agent_kit.ports import Ports

TOKEN = "admin-token"
FEEDBACK_CUSTOMER = "15551112222"


class UnusedHTTP:
    """Placeholder HTTP client; webhook parsing never calls the network."""


@dataclass
class DepthQueue(MemoryQueue):
    """Memory queue that also reports its depth, like the production queues."""

    async def depth(self) -> int:
        return len(self.pending) + len(self.in_flight)


@dataclass
class FakeAgentService:
    """Stands in for ``agent_kit.agent.service.AgentService``."""

    resumed: list[str] = field(default_factory=list)

    async def resume_approval(self, approval_id: str) -> None:
        self.resumed.append(approval_id)


@dataclass
class ExplodingGateway:
    """Channel gateway whose parser always fails."""

    channel: Channel = Channel.SMS

    async def parse_inbound(self, payload: bytes, headers: dict[str, str]) -> InboundMessage | None:
        raise RuntimeError("boom")

    async def send(self, ref: ConversationRef, text: str) -> None:
        raise AssertionError("send must not be called by the gateway")


def meta_signature(body: bytes) -> str:
    digest = hmac.new(APP_SECRET.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def build_gateways() -> dict[Channel, Any]:
    http = UnusedHTTP()
    return {
        Channel.WHATSAPP: MetaWhatsAppGateway(
            verify_token="verify-me",
            access_token="meta-access-token",
            phone_number_id=PHONE_NUMBER_ID,
            app_secret=APP_SECRET,
            api_version="v21.0",
            http=http,  # type: ignore[arg-type]
        ),
        Channel.SMS: TwilioSMSGateway(
            account_sid="AC00000000000000000000000000000000",
            auth_token="twilio-auth-token",
            phone_number="+15550000000",
            webhook_url="https://agent.example.com/webhooks/sms",
            http=http,  # type: ignore[arg-type]
        ),
        Channel.EMAIL: EmailIMAPGateway(
            imap_host="imap.example.com",
            imap_user="bot@example.com",
            imap_password="imap-password",
            smtp_host="smtp.example.com",
            from_address="ventas@concesionaria.example",
        ),
    }


def chatwoot_gateway() -> ChatwootWhatsAppGateway:
    """Chatwoot WhatsApp gateway wired to a placeholder HTTP client."""
    client = ChatwootClient(
        "https://chatwoot.example.com",
        "api-token",
        1,
        http=UnusedHTTP(),  # type: ignore[arg-type]
    )
    return ChatwootWhatsAppGateway(
        client,
        MemoryConversationStore(),
        channel_account_id="inbox-3",
        secret="chatwoot-webhook-secret",
    )


async def raw_request(
    app: Any,
    method: str,
    path: str,
    headers: list[tuple[bytes, bytes]],
    body: bytes = b"",
) -> tuple[int, bytes]:
    """Drive the ASGI app directly with raw header bytes.

    ``TestClient`` re-encodes header values as ASCII and silently drops every
    non-ASCII character, so an authenticity probe must hand the application the exact
    bytes a hostile client puts on the wire.
    """
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "root_path": "",
        "headers": [(b"host", b"testserver"), *headers],
        "client": ("testclient", 50000),
        "server": ("testserver", 80),
    }
    sent = False
    status = 0
    payload = b""

    async def receive() -> dict[str, Any]:
        nonlocal sent
        if sent:
            return {"type": "http.disconnect"}
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        nonlocal status, payload
        if message["type"] == "http.response.start":
            status = int(message["status"])
        elif message["type"] == "http.response.body":
            payload += message.get("body", b"")

    await app(scope, receive, send)
    return status, payload


def build_ports(
    *,
    queue: Any | None = None,
    audit: MemoryAuditLog | None = None,
    approvals: MemoryApprovalStore | None = None,
    channels: dict[Channel, Any] | None = None,
) -> Ports:
    return Ports(
        crm=MemoryCRM(),
        erp=MemoryERP(),
        calendar=MemoryCalendar(),
        knowledge=MemoryKnowledgeBase(),
        store=MemoryConversationStore(),
        queue=queue if queue is not None else DepthQueue(),
        audit=audit if audit is not None else MemoryAuditLog(),
        approvals=approvals if approvals is not None else MemoryApprovalStore(),
        scheduler=MemoryScheduler(),
        notifier=MemoryNotifier(),
        channels=channels if channels is not None else build_gateways(),
        inbox=None,
    )


def make_settings(**overrides: Any) -> Settings:
    return Settings(_env_file=None, **overrides)


@pytest.fixture
def settings() -> Settings:
    return make_settings()


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    ports = build_ports()
    app = build_app(settings, ports, FakeAgentService())
    with TestClient(app) as test_client:
        yield test_client


def meta_webhook(settings: Settings) -> TestClient:
    """Return a client whose only channel is Meta WhatsApp."""
    ports = build_ports(channels={Channel.WHATSAPP: build_gateways()[Channel.WHATSAPP]})
    return TestClient(build_app(settings, ports, FakeAgentService()))


class TestHealth:
    def test_health_reports_adapters_channels_and_queue_depth(self) -> None:
        ports = build_ports()
        with TestClient(build_app(make_settings(), ports, FakeAgentService())) as client:
            response = client.get("/health")

        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "ok"
        assert body["adapters"] == {
            "crm": "memory",
            "erp": "memory",
            "calendar": "memory",
            "knowledge": "memory",
            "store": "memory",
            "queue": "memory",
            "inbox": "none",
        }
        assert sorted(body["channels"]) == ["email", "sms", "whatsapp"]
        assert body["queue"] == {"depth": 0, "debounce_seconds": 8.0, "batch_size": 20}
        assert body["agent_service"] is True

    def test_health_reports_queue_depth_when_the_adapter_supports_it(self) -> None:
        queue = DepthQueue()
        ref = ConversationRef(
            channel=Channel.SMS, channel_account_id="+15550000000", customer_id="+15551112222"
        )
        message = InboundMessage(
            id="m-1",
            conversation=ref,
            sender_id="+15551112222",
            text="hi",
            received_at=NOW,
        )
        queue.pending[ref.key] = (ref, [message])
        ports = build_ports(queue=queue)
        with TestClient(build_app(make_settings(), ports, None)) as client:
            response = client.get("/health")

        assert response.json()["queue"]["depth"] == 1
        assert response.json()["agent_service"] is False

    def test_health_reports_unknown_queue_depth_when_unsupported(self) -> None:
        ports = build_ports(queue=MemoryQueue())
        with TestClient(build_app(make_settings(), ports, None)) as client:
            response = client.get("/health")

        assert response.json()["queue"]["depth"] is None


class TestChannelWebhooks:
    def test_meta_webhook_enqueues_and_answers_with_an_empty_body(self) -> None:
        settings = make_settings()
        ports = build_ports()
        body = webhook_body(text_message())
        with TestClient(build_app(settings, ports, FakeAgentService())) as client:
            response = client.post(
                "/webhooks/whatsapp",
                content=body,
                headers={"x-hub-signature-256": meta_signature(body)},
            )

        assert response.status_code == 200
        assert response.content == b""
        ref, messages = next(iter(ports.queue.pending.values()))
        assert ref.customer_id == FEEDBACK_CUSTOMER
        assert [message.id for message in messages] == ["wamid.TEXT-1"]

    def test_meta_webhook_drops_a_badly_signed_payload(self) -> None:
        settings = make_settings()
        ports = build_ports()
        body = webhook_body(text_message())
        with TestClient(build_app(settings, ports, FakeAgentService())) as client:
            response = client.post(
                "/webhooks/whatsapp",
                content=body,
                headers={"x-hub-signature-256": "sha256=deadbeef"},
            )

        assert response.status_code == 200
        assert response.content == b""
        assert ports.queue.pending == {}

    def test_meta_webhook_keeps_the_raw_body_for_signature_verification(self) -> None:
        settings = make_settings()
        ports = build_ports()
        body = webhook_body(text_message("Hola"))
        # A re-serialised body would break the HMAC; send bytes exactly as signed.
        with TestClient(build_app(settings, ports, FakeAgentService())) as client:
            response = client.post(
                "/webhooks/whatsapp",
                content=body,
                headers={
                    "content-type": "application/json",
                    "x-hub-signature-256": meta_signature(body),
                },
            )

        assert response.status_code == 200
        assert ports.queue.pending != {}

    def test_sms_webhook_enqueues_and_answers_with_a_json_status(self) -> None:
        settings = make_settings()
        ports = build_ports()
        params = {
            "From": "+15551112222",
            "Body": "Hola",
            "MessageSid": "SM11111111111111111111111111111111",
            "To": "+15550000000",
            "SmsStatus": "received",
        }
        url = "https://agent.example.com/webhooks/sms"
        signed = url + "".join(f"{name}{params[name]}" for name in sorted(params))
        signature = base64.b64encode(
            hmac.new(b"twilio-auth-token", signed.encode(), hashlib.sha1).digest()
        ).decode()
        with TestClient(build_app(settings, ports, FakeAgentService())) as client:
            response = client.post(
                "/webhooks/sms",
                data=params,
                headers={"x-twilio-signature": signature},
            )

        assert response.status_code == 200
        assert response.json() == {"status": "ok"}
        assert len(ports.queue.pending) == 1

    def test_email_webhook_enqueues_parsed_mail(self) -> None:
        settings = make_settings()
        ports = build_ports()
        raw = (
            b"From: Ada <ada@example.com>\r\n"
            b"To: ventas@concesionaria.example\r\n"
            b"Subject: Hola\r\n"
            b"Message-ID: <msg-1@example.com>\r\n"
            b"Date: Thu, 15 Jan 2026 10:00:00 +0000\r\n"
            b"Content-Type: text/plain; charset=utf-8\r\n"
            b"\r\n"
            b"Quiero un turno.\r\n"
        )
        with TestClient(build_app(settings, ports, FakeAgentService())) as client:
            response = client.post("/webhooks/email", content=raw)

        assert response.status_code == 200
        assert response.json() == {"status": "ok"}
        ref, messages = next(iter(ports.queue.pending.values()))
        assert ref.inbox_conversation_id == "<msg-1@example.com>"
        assert messages[0].text == "Quiero un turno."

    def test_unknown_channel_is_not_found(self) -> None:
        ports = build_ports()
        with TestClient(build_app(make_settings(), ports, FakeAgentService())) as client:
            response = client.post("/webhooks/telegram", content=b"{}")

        assert response.status_code == 404

    def test_disabled_channel_is_not_found(self) -> None:
        ports = build_ports(channels={})
        with TestClient(build_app(make_settings(), ports, FakeAgentService())) as client:
            response = client.post("/webhooks/whatsapp", content=b"{}")

        assert response.status_code == 404

    def test_webhook_still_answers_200_when_the_gateway_fails(self) -> None:
        ports = build_ports(channels={Channel.SMS: ExplodingGateway()})
        with TestClient(build_app(make_settings(), ports, FakeAgentService())) as client:
            response = client.post("/webhooks/sms", content=b"From=x")

        assert response.status_code == 200
        assert response.json() == {"status": "ok"}
        assert ports.queue.pending == {}


class TestMetaChallenge:
    def test_get_webhook_echoes_the_challenge(self) -> None:
        ports = build_ports()
        with TestClient(build_app(make_settings(), ports, FakeAgentService())) as client:
            response = client.get(
                "/webhooks/whatsapp",
                params={
                    "hub.mode": "subscribe",
                    "hub.challenge": "1158201444",
                    "hub.verify_token": "verify-me",
                },
            )

        assert response.status_code == 200
        assert response.text == "1158201444"
        assert response.headers["content-type"].startswith("text/plain")

    def test_get_webhook_rejects_a_wrong_verify_token(self) -> None:
        ports = build_ports()
        with TestClient(build_app(make_settings(), ports, FakeAgentService())) as client:
            response = client.get(
                "/webhooks/whatsapp",
                params={
                    "hub.mode": "subscribe",
                    "hub.challenge": "1158201444",
                    "hub.verify_token": "attacker",
                },
            )

        assert response.status_code == 403

    def test_get_webhook_is_not_implemented_for_other_channels(self) -> None:
        ports = build_ports()
        with TestClient(build_app(make_settings(), ports, FakeAgentService())) as client:
            response = client.get("/webhooks/sms")

        assert response.status_code == 404


class TestAdminAuth:
    def test_admin_routes_are_hidden_without_a_configured_token(self) -> None:
        ports = build_ports()
        with TestClient(build_app(make_settings(), ports, FakeAgentService())) as client:
            response = client.get("/admin/approvals/approval-1")

        assert response.status_code == 404

    def test_admin_routes_reject_a_wrong_token(self) -> None:
        ports = build_ports()
        settings = make_settings(admin_api_token=TOKEN)
        with TestClient(build_app(settings, ports, FakeAgentService())) as client:
            response = client.get(
                "/admin/approvals/approval-1",
                headers={"authorization": "Bearer nope"},
            )

        assert response.status_code == 401

    def test_admin_routes_accept_the_configured_token(self) -> None:
        ports = build_ports()
        settings = make_settings(admin_api_token=TOKEN)
        with TestClient(build_app(settings, ports, FakeAgentService())) as client:
            response = client.get(
                "/admin/approvals/approval-1",
                headers={"authorization": f"Bearer {TOKEN}"},
            )

        assert response.status_code == 404  # the token is right; the approval is unknown

    def test_admin_routes_reject_a_missing_authorization_header(self) -> None:
        ports = build_ports()
        settings = make_settings(admin_api_token=TOKEN)
        with TestClient(build_app(settings, ports, FakeAgentService())) as client:
            response = client.get("/admin/conversations/whatsapp:a:c/audit")

        assert response.status_code == 401


def approval_for(tool: str = "create_order") -> Approval:
    return Approval(
        id="approval-1",
        conversation=ConversationRef(
            channel=Channel.WHATSAPP,
            channel_account_id=PHONE_NUMBER_ID,
            customer_id=FEEDBACK_CUSTOMER,
        ),
        tool=tool,
        args={"product": "sedan"},
    )


def conversation_ref() -> ConversationRef:
    return approval_for().conversation


class TestAdminApprovals:
    def test_get_approval_returns_its_state(self) -> None:
        ports = build_ports()
        ports.approvals.approvals["approval-1"] = approval_for()  # type: ignore[attr-defined]
        settings = make_settings(admin_api_token=TOKEN)
        with TestClient(build_app(settings, ports, FakeAgentService())) as client:
            response = client.get(
                "/admin/approvals/approval-1",
                headers={"authorization": f"Bearer {TOKEN}"},
            )

        assert response.status_code == 200
        assert response.json() == {
            "id": "approval-1",
            "conversation": conversation_ref().key,
            "tool": "create_order",
            "args": {"product": "sedan"},
            "status": "pending",
            "decided_by": None,
        }

    def test_unknown_approval_is_not_found(self) -> None:
        ports = build_ports()
        settings = make_settings(admin_api_token=TOKEN)
        with TestClient(build_app(settings, ports, FakeAgentService())) as client:
            response = client.get(
                "/admin/approvals/missing",
                headers={"authorization": f"Bearer {TOKEN}"},
            )

        assert response.status_code == 404

    def test_approving_resumes_the_pending_tool_call(self) -> None:
        ports = build_ports()
        ports.approvals.approvals["approval-1"] = approval_for()  # type: ignore[attr-defined]
        agent = FakeAgentService()
        settings = make_settings(admin_api_token=TOKEN)
        with TestClient(build_app(settings, ports, agent)) as client:
            response = client.post(
                "/admin/approvals/approval-1/decide",
                json={"decision": "approved", "by": "supervisor@example.com"},
                headers={"authorization": f"Bearer {TOKEN}"},
            )

        assert response.status_code == 200
        assert response.json()["status"] == "approved"
        assert response.json()["decided_by"] == "supervisor@example.com"
        assert agent.resumed == ["approval-1"]
        stored = ports.approvals.approvals["approval-1"]  # type: ignore[attr-defined]
        assert stored.status.value == "approved"

    def test_rejecting_does_not_resume_the_tool_call(self) -> None:
        ports = build_ports()
        ports.approvals.approvals["approval-1"] = approval_for()  # type: ignore[attr-defined]
        agent = FakeAgentService()
        settings = make_settings(admin_api_token=TOKEN)
        with TestClient(build_app(settings, ports, agent)) as client:
            response = client.post(
                "/admin/approvals/approval-1/decide",
                json={"decision": "rejected", "by": "supervisor"},
                headers={"authorization": f"Bearer {TOKEN}"},
            )

        assert response.status_code == 200
        assert response.json()["status"] == "rejected"
        assert agent.resumed == []

    def test_deciding_an_unknown_approval_is_not_found(self) -> None:
        ports = build_ports()
        settings = make_settings(admin_api_token=TOKEN)
        with TestClient(build_app(settings, ports, FakeAgentService())) as client:
            response = client.post(
                "/admin/approvals/missing/decide",
                json={"decision": "approved", "by": "supervisor"},
                headers={"authorization": f"Bearer {TOKEN}"},
            )

        assert response.status_code == 404

    def test_invalid_decision_is_rejected(self) -> None:
        ports = build_ports()
        ports.approvals.approvals["approval-1"] = approval_for()  # type: ignore[attr-defined]
        settings = make_settings(admin_api_token=TOKEN)
        with TestClient(build_app(settings, ports, FakeAgentService())) as client:
            response = client.post(
                "/admin/approvals/approval-1/decide",
                json={"decision": "maybe", "by": "supervisor"},
                headers={"authorization": f"Bearer {TOKEN}"},
            )

        assert response.status_code == 422


class TestAdminAudit:
    def test_conversation_audit_returns_only_its_events(self) -> None:
        ports = build_ports()
        ref = conversation_ref()
        other = ConversationRef(
            channel=Channel.SMS, channel_account_id="+15550000000", customer_id="+15559998888"
        )
        audit: MemoryAuditLog = ports.audit  # type: ignore[assignment]
        audit.events.extend(
            [
                AuditEvent(
                    id="event-1",
                    conversation=ref,
                    type=AuditEventType.MESSAGE,
                    data={"text": "hola"},
                    at=datetime(2026, 1, 15, 12, 0, tzinfo=UTC),
                    duration_ms=12,
                ),
                AuditEvent(id="event-2", conversation=other, type=AuditEventType.ERROR),
            ]
        )
        settings = make_settings(admin_api_token=TOKEN)
        with TestClient(build_app(settings, ports, FakeAgentService())) as client:
            response = client.get(
                f"/admin/conversations/{ref.key}/audit",
                headers={"authorization": f"Bearer {TOKEN}"},
            )

        assert response.status_code == 200
        body = response.json()
        assert body["conversation"] == ref.key
        assert body["supported"] is True
        assert [event["id"] for event in body["events"]] == ["event-1"]
        assert body["events"][0] == {
            "id": "event-1",
            "type": "message",
            "data": {"text": "hola"},
            "at": "2026-01-15T12:00:00+00:00",
            "duration_ms": 12,
        }

    def test_conversation_audit_is_empty_for_an_unknown_key(self) -> None:
        ports = build_ports()
        settings = make_settings(admin_api_token=TOKEN)
        with TestClient(build_app(settings, ports, FakeAgentService())) as client:
            response = client.get(
                "/admin/conversations/whatsapp:x:y/audit",
                headers={"authorization": f"Bearer {TOKEN}"},
            )

        assert response.status_code == 200
        assert response.json()["events"] == []


def test_webhook_payload_keeps_meta_json_envelope() -> None:
    # The gateway must forward the exact bytes; a JSON round-trip would break the HMAC.
    body = webhook_body(text_message())
    assert json.loads(body)["object"] == "whatsapp_business_account"


class TestRawHeaderRobustness:
    """Non-ASCII header bytes must drop or reject the request, never answer ``500``."""

    async def test_non_ascii_twilio_signature_is_dropped(self) -> None:
        ports = build_ports()
        app = build_app(make_settings(), ports, None)
        body = b"From=%2B15551112222&Body=hola&MessageSid=SM1&To=%2B15550000000"

        status, payload = await raw_request(
            app, "POST", "/webhooks/sms", [(b"x-twilio-signature", b"sha256=\xc3\xbc")], body
        )

        assert status == 200
        assert payload == b'{"status":"ok"}'
        assert ports.queue.pending == {}

    async def test_non_ascii_chatwoot_signature_is_dropped(self) -> None:
        ports = build_ports(channels={Channel.WHATSAPP: chatwoot_gateway()})
        app = build_app(make_settings(), ports, None)
        headers = [
            (b"content-type", b"application/json"),
            (b"x-chatwoot-signature", b"sha256=\xc3\xbc"),
            (b"x-chatwoot-timestamp", b"1768478400"),
        ]

        status, payload = await raw_request(app, "POST", "/webhooks/whatsapp", headers, b"{}")

        assert status == 200
        assert payload == b""
        assert ports.queue.pending == {}

    async def test_non_ascii_admin_bearer_token_is_unauthorized(self) -> None:
        settings = make_settings(admin_api_token=TOKEN)
        app = build_app(settings, build_ports(), None)

        status, _ = await raw_request(
            app, "GET", "/admin/approvals/approval-1", [(b"authorization", b"Bearer \xc3\xbc")]
        )

        assert status == 401
