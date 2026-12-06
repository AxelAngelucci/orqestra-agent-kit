"""Unit tests for the IMAP/SMTP email channel gateway."""

from __future__ import annotations

import base64
import imaplib
import smtplib
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any, ClassVar

import pytest
from tests.contract.suite import check_channel_gateway

from agent_kit.adapters.channels.email_imap.gateway import EmailIMAPGateway, EmailPoller
from agent_kit.domain import AttachmentKind, Channel, ConversationRef

FROM_ADDRESS = "ventas@concesionaria.example"
CUSTOMER = "ada@example.com"


def raw_email(
    *,
    sender: str = f"Ada Lovelace <{CUSTOMER}>",
    subject: str = "Quiero un turno",
    message_id: str = "<msg-1@example.com>",
    body: str = "Hola, quiero un turno para el sabado.",
    extra_headers: tuple[tuple[str, str], ...] = (),
    content_type: str = 'text/plain; charset="utf-8"',
    payload: bytes | None = None,
) -> bytes:
    """Build a minimal RFC 822 message by hand."""
    headers = [
        f"From: {sender}",
        f"To: {FROM_ADDRESS}",
        f"Subject: {subject}",
        f"Message-ID: {message_id}",
        "Date: Thu, 15 Jan 2026 10:00:00 +0000",
        "MIME-Version: 1.0",
        f"Content-Type: {content_type}",
        "Content-Transfer-Encoding: 8bit",
        *(f"{name}: {value}" for name, value in extra_headers),
    ]
    body_bytes = payload if payload is not None else body.encode("utf-8")
    return "\r\n".join(headers).encode("utf-8") + b"\r\n\r\n" + body_bytes


def raw_email_with_attachment() -> bytes:
    pdf = base64.b64encode(b"%PDF-1.4 fake").decode("ascii")
    return (
        "From: Ada Lovelace <ada@example.com>\r\n"
        f"To: {FROM_ADDRESS}\r\n"
        "Subject: Cotizacion\r\n"
        "Message-ID: <msg-attachment@example.com>\r\n"
        "Date: Thu, 15 Jan 2026 10:00:00 +0000\r\n"
        "MIME-Version: 1.0\r\n"
        'Content-Type: multipart/mixed; boundary="BOUNDARY"\r\n'
        "\r\n"
        "--BOUNDARY\r\n"
        'Content-Type: text/plain; charset="utf-8"\r\n'
        "\r\n"
        "Adjunto la documentacion.\r\n"
        "--BOUNDARY\r\n"
        'Content-Type: application/pdf; name="docs.pdf"\r\n'
        "Content-Transfer-Encoding: base64\r\n"
        'Content-Disposition: attachment; filename="docs.pdf"\r\n'
        "\r\n"
        f"{pdf}\r\n"
        "--BOUNDARY--\r\n"
    ).encode()


class FakeIMAP:
    """Minimal stand-in for ``imaplib.IMAP4_SSL``."""

    instances: ClassVar[list[FakeIMAP]] = []
    next_messages: ClassVar[dict[bytes, bytes]] = {}

    def __init__(self, host: str, port: int = 993, **kwargs: Any) -> None:
        self.host = host
        self.port = port
        self.messages: dict[bytes, bytes] = dict(FakeIMAP.next_messages)
        self.store_calls: list[tuple[bytes, str, str]] = []
        self.logged_in: tuple[str, str] | None = None
        self.mailbox: str | None = None
        self.logged_out = False
        FakeIMAP.instances.append(self)

    def login(self, user: str, password: str) -> tuple[str, str]:
        self.logged_in = (user, password)
        return ("OK", [b"logged in"])

    def select(self, mailbox: str = "INBOX", readonly: bool = False) -> tuple[str, list[bytes]]:
        self.mailbox = mailbox
        return ("OK", [str(len(self.messages)).encode()])

    def search(self, charset: str | None, *criteria: str) -> tuple[str, list[bytes]]:
        return ("OK", [b" ".join(self.messages)])

    def fetch(self, message_set: bytes, message_parts: str) -> tuple[str, list[Any]]:
        raw = self.messages[message_set]
        prefix = f"1 (RFC822 {len(raw)}".encode()
        return ("OK", [(prefix, raw), b")"])

    def store(self, message_set: bytes, command: str, flags: str) -> tuple[str, list[bytes]]:
        self.store_calls.append((message_set, command, flags))
        return ("OK", [b"stored"])

    def logout(self) -> tuple[str, list[bytes]]:
        self.logged_out = True
        return ("BYE", [b"bye"])


class FakeSMTP:
    """Minimal stand-in for ``smtplib.SMTP``."""

    instances: ClassVar[list[FakeSMTP]] = []

    def __init__(self, host: str, port: int = 587, **kwargs: Any) -> None:
        self.host = host
        self.port = port
        self.starttls_called = False
        self.login_called: tuple[str, str] | None = None
        self.messages: list[Any] = []
        FakeSMTP.instances.append(self)

    def __enter__(self) -> FakeSMTP:
        return self

    def __exit__(self, *exc_info: object) -> None:
        return None

    def starttls(self) -> None:
        self.starttls_called = True

    def login(self, user: str, password: str) -> None:
        self.login_called = (user, password)

    def send_message(self, message: Any) -> None:
        self.messages.append(message)


@pytest.fixture(autouse=True)
def fake_servers(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    FakeIMAP.instances = []
    FakeIMAP.next_messages = {}
    FakeSMTP.instances = []
    monkeypatch.setattr(imaplib, "IMAP4_SSL", FakeIMAP)
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    yield


@pytest.fixture
def gateway() -> EmailIMAPGateway:
    return EmailIMAPGateway(
        imap_host="imap.example.com",
        imap_port=993,
        imap_user="bot@example.com",
        imap_password="imap-password",
        imap_mailbox="INBOX",
        smtp_host="smtp.example.com",
        smtp_port=587,
        smtp_user="bot@example.com",
        smtp_password="smtp-password",
        smtp_starttls=True,
        from_address=FROM_ADDRESS,
    )


def ref_for(thread: str = "<msg-1@example.com>") -> ConversationRef:
    return ConversationRef(
        channel=Channel.EMAIL,
        channel_account_id=FROM_ADDRESS,
        customer_id=CUSTOMER,
        inbox_conversation_id=thread,
    )


class TestParseInbound:
    async def test_plain_text_email_becomes_an_inbound_message(
        self, gateway: EmailIMAPGateway
    ) -> None:
        message = await gateway.parse_inbound(raw_email(), {})

        assert message is not None
        assert message.id == "<msg-1@example.com>"
        assert message.text == "Hola, quiero un turno para el sabado."
        assert message.sender_id == CUSTOMER
        assert message.received_at == datetime(2026, 1, 15, 10, 0, tzinfo=UTC)
        assert message.conversation.channel is Channel.EMAIL
        assert message.conversation.channel_account_id == FROM_ADDRESS
        assert message.conversation.customer_id == CUSTOMER
        assert message.conversation.inbox_conversation_id == "<msg-1@example.com>"
        assert message.attachments == []

    async def test_reply_keeps_the_thread_root_of_the_references_chain(
        self, gateway: EmailIMAPGateway
    ) -> None:
        raw = raw_email(
            subject="Re: Quiero un turno",
            message_id="<msg-reply@example.com>",
            extra_headers=(
                ("In-Reply-To", "<msg-root@example.com>"),
                ("References", "<msg-root@example.com> <msg-reply-parent@example.com>"),
            ),
        )

        message = await gateway.parse_inbound(raw, {})

        assert message is not None
        assert message.conversation.inbox_conversation_id == "<msg-root@example.com>"

    async def test_attachment_is_base64_encoded(self, gateway: EmailIMAPGateway) -> None:
        message = await gateway.parse_inbound(raw_email_with_attachment(), {})

        assert message is not None
        assert message.text == "Adjunto la documentacion."
        assert len(message.attachments) == 1
        attachment = message.attachments[0]
        assert attachment.kind is AttachmentKind.FILE
        assert base64.b64decode(attachment.data or "") == b"%PDF-1.4 fake"

    async def test_image_attachment_keeps_its_kind(self, gateway: EmailIMAPGateway) -> None:
        png = base64.b64encode(b"\x89PNG fake").decode("ascii")
        raw = (
            "From: Ada Lovelace <ada@example.com>\r\n"
            f"To: {FROM_ADDRESS}\r\n"
            "Subject: Foto\r\n"
            "Message-ID: <msg-image@example.com>\r\n"
            "Date: Thu, 15 Jan 2026 10:00:00 +0000\r\n"
            "MIME-Version: 1.0\r\n"
            'Content-Type: multipart/mixed; boundary="BOUNDARY"\r\n'
            "\r\n"
            "--BOUNDARY\r\n"
            'Content-Type: text/plain; charset="utf-8"\r\n'
            "\r\n"
            "Mira la foto.\r\n"
            "--BOUNDARY\r\n"
            'Content-Type: image/jpeg; name="foto.jpg"\r\n'
            "Content-Transfer-Encoding: base64\r\n"
            'Content-Disposition: attachment; filename="foto.jpg"\r\n'
            "\r\n"
            f"{png}\r\n"
            "--BOUNDARY--\r\n"
        ).encode()

        message = await gateway.parse_inbound(raw, {})

        assert message is not None
        assert message.attachments[0].kind is AttachmentKind.IMAGE

    async def test_auto_reply_is_ignored(self, gateway: EmailIMAPGateway) -> None:
        raw = raw_email(extra_headers=(("Auto-Submitted", "auto-replied"),))

        assert await gateway.parse_inbound(raw, {}) is None

    async def test_out_of_office_subject_is_ignored(self, gateway: EmailIMAPGateway) -> None:
        raw = raw_email(subject="Out of Office: back on Monday")

        assert await gateway.parse_inbound(raw, {}) is None

    async def test_mailing_list_message_is_ignored(self, gateway: EmailIMAPGateway) -> None:
        raw = raw_email(extra_headers=(("List-Id", "<cars.example.com>"),))

        assert await gateway.parse_inbound(raw, {}) is None

    async def test_bulk_precedence_message_is_ignored(self, gateway: EmailIMAPGateway) -> None:
        raw = raw_email(extra_headers=(("Precedence", "bulk"),))

        assert await gateway.parse_inbound(raw, {}) is None

    async def test_bounce_from_mailer_daemon_is_ignored(self, gateway: EmailIMAPGateway) -> None:
        raw = raw_email(
            sender="Mail Delivery Subsystem <MAILER-DAEMON@example.com>",
            extra_headers=(("X-Failed-Recipients", CUSTOMER),),
        )

        assert await gateway.parse_inbound(raw, {}) is None

    async def test_delivery_status_report_is_ignored(self, gateway: EmailIMAPGateway) -> None:
        raw = raw_email(
            subject="Returned mail",
            content_type='multipart/report; report-type=delivery-status; boundary="B"',
            payload=(b"--B\r\nContent-Type: text/plain\r\n\r\nDelivery failed.\r\n--B--\r\n"),
        )

        assert await gateway.parse_inbound(raw, {}) is None

    async def test_message_without_sender_is_ignored(self, gateway: EmailIMAPGateway) -> None:
        raw = raw_email(sender="")

        assert await gateway.parse_inbound(raw, {}) is None

    async def test_message_without_message_id_gets_a_deterministic_id(
        self, gateway: EmailIMAPGateway
    ) -> None:
        raw = (
            "From: Ada Lovelace <ada@example.com>\r\n"
            f"To: {FROM_ADDRESS}\r\n"
            "Subject: Hola\r\n"
            "Date: Thu, 15 Jan 2026 10:00:00 +0000\r\n"
            "Content-Type: text/plain\r\n"
            "\r\n"
            "Hola.\r\n"
        ).encode()

        first = await gateway.parse_inbound(raw, {})
        second = await gateway.parse_inbound(raw, {})

        assert first is not None
        assert first.id == second.id if second is not None else False
        assert first.id.startswith("<generated-")

    async def test_garbage_payload_is_ignored(self, gateway: EmailIMAPGateway) -> None:
        assert await gateway.parse_inbound(b"\x00\x01 not an email", {}) is None


class TestSend:
    async def test_send_uses_smtp_starttls_and_threads_the_reply(
        self, gateway: EmailIMAPGateway
    ) -> None:
        await gateway.parse_inbound(raw_email(), {})

        result = await gateway.send(ref_for(), "Confirmado para el sabado.")

        assert result is None
        assert len(FakeSMTP.instances) == 1
        smtp = FakeSMTP.instances[0]
        assert (smtp.host, smtp.port) == ("smtp.example.com", 587)
        assert smtp.starttls_called is True
        assert smtp.login_called == ("bot@example.com", "smtp-password")
        assert len(smtp.messages) == 1
        sent = smtp.messages[0]
        assert sent["From"] == FROM_ADDRESS
        assert sent["To"] == CUSTOMER
        assert sent["Subject"] == "Re: Quiero un turno"
        assert sent["In-Reply-To"] == "<msg-1@example.com>"
        assert sent["References"] == "<msg-1@example.com>"
        assert "Confirmado para el sabado." in sent.get_content()

    async def test_send_without_a_known_thread_uses_a_generic_subject(
        self, gateway: EmailIMAPGateway
    ) -> None:
        await gateway.send(ref_for("<unknown@example.com>"), "Hola")

        sent = FakeSMTP.instances[0].messages[0]
        assert sent["Subject"] == "Re: your message"
        assert sent["In-Reply-To"] == "<unknown@example.com>"

    async def test_send_skips_login_without_credentials(self) -> None:
        gateway = EmailIMAPGateway(
            imap_host="imap.example.com",
            imap_user="bot@example.com",
            imap_password="imap-password",
            smtp_host="smtp.example.com",
            smtp_starttls=False,
            from_address=FROM_ADDRESS,
        )

        await gateway.send(ref_for(), "Hola")

        smtp = FakeSMTP.instances[0]
        assert smtp.starttls_called is False
        assert smtp.login_called is None


class TestPollOnce:
    async def test_poll_once_returns_unseen_messages_and_marks_them_seen(
        self, gateway: EmailIMAPGateway
    ) -> None:
        FakeIMAP.next_messages = {
            b"1": raw_email(message_id="<msg-a@example.com>", body="Primero"),
            b"2": raw_email(
                message_id="<msg-b@example.com>",
                body="Segundo",
                extra_headers=(("Auto-Submitted", "auto-replied"),),
            ),
        }
        poller = EmailPoller(gateway, poll_seconds=30)

        pairs = await poller.poll_once()

        assert len(FakeIMAP.instances) == 1
        instance = FakeIMAP.instances[0]
        assert instance.logged_in == ("bot@example.com", "imap-password")
        assert instance.mailbox == "INBOX"
        assert instance.logged_out is True
        assert instance.store_calls == [
            (b"1", "+FLAGS", "\\Seen"),
            (b"2", "+FLAGS", "\\Seen"),
        ]
        assert [message.id for _, message in pairs] == ["<msg-a@example.com>"]
        assert pairs[0][0].customer_id == CUSTOMER
        assert pairs[0][0].channel is Channel.EMAIL
        assert pairs[0][1].text == "Primero"

    async def test_poll_once_returns_an_empty_list_without_mail(
        self, gateway: EmailIMAPGateway
    ) -> None:
        poller = EmailPoller(gateway, poll_seconds=30)

        assert await poller.poll_once() == []
        assert FakeIMAP.instances[0].store_calls == []


async def test_gateway_satisfies_the_channel_gateway_contract(
    gateway: EmailIMAPGateway,
) -> None:
    await check_channel_gateway(
        gateway,
        inbound_payload=raw_email(),
        inbound_headers={},
        channel=Channel.EMAIL,
    )
