"""Ports (typing protocols) of the hexagonal architecture.

Only ``agent_kit.domain`` and ``agent_kit.config`` may be imported by adapters
besides the port they implement. A ``Ports`` container groups one wired set so the
gateway, worker and agent service receive everything through a single object.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from agent_kit.domain.channel import Channel
from agent_kit.ports.approvals import ApprovalStore
from agent_kit.ports.audit import AuditLog
from agent_kit.ports.calendar import Calendar
from agent_kit.ports.channel_gateway import ChannelGateway
from agent_kit.ports.crm import CRM
from agent_kit.ports.erp import ERP
from agent_kit.ports.inbox import Inbox
from agent_kit.ports.knowledge import KnowledgeBase
from agent_kit.ports.notifier import Notifier
from agent_kit.ports.queue import Queue
from agent_kit.ports.scheduler import Scheduler
from agent_kit.ports.store import ConversationStore


@dataclass(frozen=True, slots=True)
class Ports:
    """One wired implementation per port.

    ``inbox`` is optional because Chatwoot-like inboxes are deployed separately.
    ``channels`` holds one gateway per enabled channel.
    """

    crm: CRM
    erp: ERP
    calendar: Calendar
    knowledge: KnowledgeBase
    store: ConversationStore
    queue: Queue
    audit: AuditLog
    approvals: ApprovalStore
    scheduler: Scheduler
    notifier: Notifier
    channels: dict[Channel, ChannelGateway] = field(default_factory=dict)
    inbox: Inbox | None = None

    def gateway_for(self, channel: Channel) -> ChannelGateway:
        """Return the gateway for ``channel``.

        Raises:
            LookupError: when the channel is not enabled in this deployment.
        """
        try:
            return self.channels[channel]
        except KeyError:
            raise LookupError(f"no channel gateway configured for {channel.value}") from None


__all__ = [
    "CRM",
    "ERP",
    "ApprovalStore",
    "AuditLog",
    "Calendar",
    "ChannelGateway",
    "ConversationStore",
    "Inbox",
    "KnowledgeBase",
    "Notifier",
    "Ports",
    "Queue",
    "Scheduler",
]
