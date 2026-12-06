"""Logging notifier: writes notifications to the log and to the audit log.

``Notifier`` carries the out-of-band alerts of the business (a handoff waiting, an
approval pending, a failed run). In the boilerplate they go to the application log
and to the ``AuditLog`` so they show up next to the conversation they belong to;
wiring them to a chat provider (Slack, or WhatsApp to the salesperson) is a later
adapter: implement ``Notifier`` in a new module and select it in the wiring, no
other code changes.

Notifications are out of band, so they have no conversation of their own: the audit
event uses a synthetic ``ConversationRef`` whose ``customer_id`` is the recipient
(the phone number or e-mail address the message was addressed to).
"""

from __future__ import annotations

import logging
from uuid import uuid4

from agent_kit.domain.audit import AuditEvent, AuditEventType
from agent_kit.domain.channel import Channel
from agent_kit.domain.messages import ConversationRef
from agent_kit.ports.audit import AuditLog

#: Account id used in the synthetic conversation of a notification audit event.
NOTIFIER_ACCOUNT_ID = "notifier"


class LoggingNotifier:
    """``Notifier`` that logs the notification and records it in the audit log."""

    def __init__(
        self,
        audit: AuditLog | None = None,
        *,
        logger: logging.Logger | None = None,
        channel: Channel = Channel.SMS,
    ) -> None:
        self._audit = audit
        self._logger = logger if logger is not None else logging.getLogger(__name__)
        self._channel = channel

    async def notify(self, recipient: str, text: str, link: str | None = None) -> None:
        """Log the notification and, when an audit log is wired, record it."""
        self._logger.info("notification to %s: %s%s", recipient, text, f" ({link})" if link else "")
        if self._audit is None:
            return
        await self._audit.record(
            AuditEvent(
                id=uuid4().hex,
                conversation=ConversationRef(
                    channel=self._channel,
                    channel_account_id=NOTIFIER_ACCOUNT_ID,
                    customer_id=recipient,
                ),
                type=AuditEventType.HANDOFF,
                data={"recipient": recipient, "text": text, "link": link},
            )
        )


__all__ = ["NOTIFIER_ACCOUNT_ID", "LoggingNotifier"]
