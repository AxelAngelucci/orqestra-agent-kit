"""IMAP/SMTP email channel gateway.

``EmailIMAPGateway`` implements ``ports.ChannelGateway`` for ``Channel.EMAIL`` using
the standard library only: ``email`` parses RFC 822 messages, ``imaplib`` polls the
mailbox and ``smtplib`` sends replies. Blocking calls run in ``asyncio.to_thread`` so
the FastAPI gateway and the worker stay responsive.

``parse_inbound`` returns ``None`` for everything that is not a person writing in:
auto-replies (``Auto-Submitted``, out-of-office subjects), mailing lists
(``List-Id``, ``Precedence: bulk``) and bounces (delivery status reports,
``MAILER-DAEMON``, ``X-Failed-Recipients``). The thread root (first ``References``
entry, else ``In-Reply-To``, else the message id) becomes
``ConversationRef.inbox_conversation_id`` and is reused as ``In-Reply-To`` when
answering, so replies stay in the same mail thread.

``EmailPoller.poll_once`` fetches unseen messages with ``SEARCH UNSEEN``, marks each
one seen and returns the parsed pairs for the worker to enqueue.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import imaplib
import smtplib
from datetime import UTC, datetime
from email import message_from_bytes, policy
from email.message import EmailMessage, Message
from email.utils import parseaddr, parsedate_to_datetime

from agent_kit.domain import (
    Attachment,
    AttachmentKind,
    Channel,
    ConversationRef,
    InboundMessage,
)

#: Precedence header values used by bulk senders.
BULK_PRECEDENCE = frozenset({"bulk", "junk", "list", "auto_reply"})

#: Message-id generators and postmasters that only deliver bounces.
BOUNCE_SENDERS = frozenset({"mailer-daemon", "postmaster"})

#: Subjects automated replies use when they forget the ``Auto-Submitted`` header.
AUTO_REPLY_SUBJECT_MARKERS = (
    "out of office",
    "out of the office",
    "automatic reply",
    "auto-reply",
    "autoreply",
    "abwesenheit",
)


def _kind_for(content_type: str) -> AttachmentKind:
    """Map a MIME type to the domain attachment kind."""
    maintype = content_type.split("/", 1)[0].lower()
    if maintype == "image":
        return AttachmentKind.IMAGE
    if maintype == "audio":
        return AttachmentKind.AUDIO
    return AttachmentKind.FILE


class EmailIMAPGateway:
    """Email transport with IMAP polling and SMTP replies."""

    channel = Channel.EMAIL

    def __init__(
        self,
        *,
        imap_host: str,
        imap_user: str,
        imap_password: str,
        smtp_host: str,
        from_address: str,
        imap_port: int = 993,
        imap_mailbox: str = "INBOX",
        smtp_port: int = 587,
        smtp_user: str | None = None,
        smtp_password: str | None = None,
        smtp_starttls: bool = True,
        timeout_seconds: float = 30.0,
    ) -> None:
        self.imap_host = imap_host
        self.imap_port = imap_port
        self.imap_user = imap_user
        self.imap_password = imap_password
        self.imap_mailbox = imap_mailbox
        self.smtp_host = smtp_host
        self.smtp_port = smtp_port
        self.smtp_user = smtp_user
        self.smtp_password = smtp_password
        self.smtp_starttls = smtp_starttls
        self.from_address = from_address
        self.timeout_seconds = timeout_seconds
        # Best-effort subject memory so replies keep the original subject.
        self._subjects: dict[str, str] = {}

    # --- inbound ----------------------------------------------------------
    async def parse_inbound(self, payload: bytes, headers: dict[str, str]) -> InboundMessage | None:
        """Parse one raw RFC 822 message; ``None`` when it is not a customer reply.

        ``headers`` is unused (IMAP polling has no HTTP headers) and kept for the
        ``ChannelGateway`` contract.
        """
        del headers
        message = _parse_message(payload)
        if message is None:
            return None
        sender = _sender_address(message)
        if sender is None or _is_automated(message, sender):
            return None
        message_id = str(message.get("Message-ID") or "").strip() or _generated_id(payload)
        thread = _thread_root(message, message_id)
        if thread != message_id:
            self._subjects.setdefault(thread, _subject(message))
        self._subjects.setdefault(message_id, _subject(message))
        return InboundMessage(
            id=message_id,
            conversation=ConversationRef(
                channel=Channel.EMAIL,
                channel_account_id=self.from_address,
                customer_id=sender,
                inbox_conversation_id=thread,
            ),
            sender_id=sender,
            text=_plain_text(message),
            received_at=_received_at(message),
            attachments=_attachments(message),
        )

    # --- outbound ---------------------------------------------------------
    async def send(self, ref: ConversationRef, text: str) -> None:
        """Send a plain-text reply through SMTP (STARTTLS by default)."""
        await asyncio.to_thread(self._send_sync, ref, text)

    def _send_sync(self, ref: ConversationRef, text: str) -> None:
        message = EmailMessage()
        message["From"] = self.from_address
        message["To"] = ref.customer_id
        subject = self._subjects.get(ref.inbox_conversation_id or "")
        message["Subject"] = _reply_subject(subject) if subject else "Re: your message"
        if ref.inbox_conversation_id:
            message["In-Reply-To"] = ref.inbox_conversation_id
            message["References"] = ref.inbox_conversation_id
        message.set_content(text)
        with smtplib.SMTP(self.smtp_host, self.smtp_port, timeout=self.timeout_seconds) as smtp:
            if self.smtp_starttls:
                smtp.starttls()
            if self.smtp_user and self.smtp_password is not None:
                smtp.login(self.smtp_user, self.smtp_password)
            smtp.send_message(message)


class EmailPoller:
    """Fetches unseen mail from the IMAP mailbox for the worker to enqueue."""

    def __init__(self, gateway: EmailIMAPGateway, poll_seconds: int = 60) -> None:
        self._gateway = gateway
        self.poll_seconds = poll_seconds

    async def poll_once(self) -> list[tuple[ConversationRef, InboundMessage]]:
        """Return the parsed unseen messages, marking every fetched message seen."""
        raws = await asyncio.to_thread(self._fetch_unseen)
        pairs: list[tuple[ConversationRef, InboundMessage]] = []
        for raw in raws:
            message = await self._gateway.parse_inbound(raw, {})
            if message is not None:
                pairs.append((message.conversation, message))
        return pairs

    def _fetch_unseen(self) -> list[bytes]:
        """Blocking IMAP fetch (runs in a worker thread)."""
        gateway = self._gateway
        client = imaplib.IMAP4_SSL(gateway.imap_host, gateway.imap_port)
        raws: list[bytes] = []
        try:
            client.login(gateway.imap_user, gateway.imap_password)
            client.select(gateway.imap_mailbox)
            status, data = client.search(None, "UNSEEN")
            if status != "OK" or not data or not data[0]:
                return raws
            for number in data[0].split():
                fetch_status, parts = client.fetch(number, "(RFC822)")
                if fetch_status != "OK":
                    continue
                for part in parts:
                    if isinstance(part, tuple):
                        raws.append(part[1])
                # Marking seen keeps the next poll cheap and avoids double answers.
                client.store(number, "+FLAGS", "\\Seen")
        finally:
            client.logout()
        return raws


def _parse_message(payload: bytes) -> EmailMessage | None:
    """Parse raw bytes as an RFC 822 message."""
    try:
        # ``policy.default`` yields the modern ``EmailMessage`` API (``get_body``, ...).
        return message_from_bytes(payload, policy=policy.default)
    except Exception:  # pragma: no cover - defensive: the parser accepts almost anything
        return None


def _sender_address(message: Message) -> str | None:
    """Return the bare ``From`` address, or ``None`` when the message has none."""
    _, address = parseaddr(str(message.get("From") or ""))
    address = address.strip()
    return address if "@" in address else None


def _is_automated(message: Message, sender: str) -> bool:
    """Whether the message is an auto-reply, a list post or a bounce."""
    auto_submitted = str(message.get("Auto-Submitted") or "").strip().lower()
    if auto_submitted and auto_submitted != "no":
        return True
    if str(message.get("X-Autoreply") or message.get("X-Autorespond") or "").strip():
        return True
    if str(message.get("Precedence") or "").strip().lower() in BULK_PRECEDENCE:
        return True
    if message.get("List-Id") or message.get("List-Unsubscribe"):
        return True
    if message.get_content_type() == "multipart/report":
        return True
    if message.get("X-Failed-Recipients"):
        return True
    if sender.split("@", 1)[0].lower() in BOUNCE_SENDERS:
        return True
    subject = _subject(message).lower()
    return any(marker in subject for marker in AUTO_REPLY_SUBJECT_MARKERS)


def _subject(message: Message) -> str:
    """Return the decoded subject."""
    return str(message.get("Subject") or "").strip()


def _reply_subject(subject: str) -> str:
    """Prefix ``subject`` with ``Re:`` unless it already is a reply."""
    return subject if subject.lower().startswith("re:") else f"Re: {subject}"


def _thread_root(message: Message, message_id: str) -> str:
    """Return the id of the conversation this message belongs to."""
    references = str(message.get("References") or "").split()
    if references:
        return references[0]
    in_reply_to = str(message.get("In-Reply-To") or "").split()
    if in_reply_to:
        return in_reply_to[0]
    return message_id


def _generated_id(payload: bytes) -> str:
    """Return a stable message id for messages that carry no ``Message-ID``."""
    digest = hashlib.sha256(payload).hexdigest()[:32]
    return f"<generated-{digest}@agent-kit>"


def _received_at(message: Message) -> datetime:
    """Return the ``Date`` header as an aware datetime (now when unusable)."""
    try:
        received = parsedate_to_datetime(str(message.get("Date") or ""))
    except (TypeError, ValueError):
        received = datetime.now(UTC)
    if received.tzinfo is None:
        received = received.replace(tzinfo=UTC)
    return received


def _plain_text(message: EmailMessage) -> str:
    """Return the ``text/plain`` body of the message."""
    try:
        part = message.get_body(preferencelist=("plain",))
        if part is None:
            return ""
        content = part.get_content()
    except (KeyError, LookupError, ValueError, UnicodeDecodeError):
        return ""
    return content.strip() if isinstance(content, str) else ""


def _attachments(message: Message) -> list[Attachment]:
    """Return every attachment as base64 ``data`` (the poller already holds the bytes)."""
    if not message.is_multipart():
        return []
    attachments: list[Attachment] = []
    for part in message.walk():
        if part.is_multipart():
            continue
        filename = part.get_filename()
        if part.get_content_disposition() != "attachment" and not filename:
            continue
        payload = part.get_payload(decode=True)
        if not isinstance(payload, bytes) or not payload:
            continue
        attachments.append(
            Attachment(
                kind=_kind_for(part.get_content_type()),
                data=base64.b64encode(payload).decode("ascii"),
                description=filename,
            )
        )
    return attachments


__all__ = [
    "AUTO_REPLY_SUBJECT_MARKERS",
    "BOUNCE_SENDERS",
    "BULK_PRECEDENCE",
    "EmailIMAPGateway",
    "EmailPoller",
]
