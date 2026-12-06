"""Pure domain entities shared by every adapter.

Nothing in this package performs I/O: entities are frozen dataclasses, enums are
string enums, validation happens in ``__post_init__``.
"""

from __future__ import annotations

from agent_kit.domain.audit import AuditEvent, AuditEventType
from agent_kit.domain.business import BusinessProfile
from agent_kit.domain.channel import Channel, InboxStatus
from agent_kit.domain.contact import Contact
from agent_kit.domain.conversation import Conversation, Message
from agent_kit.domain.decision import VALID_ACTIONS, Decision, DecisionAction
from agent_kit.domain.erp import Money, Order, OrderStatus, ProductPrice, Quote, StockLevel
from agent_kit.domain.handoff import Approval, ApprovalStatus, HandoffSummary
from agent_kit.domain.knowledge import Snippet
from agent_kit.domain.lead import (
    HOT_THRESHOLD,
    WARM_THRESHOLD,
    LeadCriteria,
    LeadQualification,
    Temperature,
    temperature_for_score,
)
from agent_kit.domain.messages import (
    Attachment,
    AttachmentKind,
    ConversationRef,
    InboundMessage,
    OutboundMessage,
)
from agent_kit.domain.scheduling import JobKind, ScheduledJob
from agent_kit.domain.tools import (
    Booking,
    BookingStatus,
    QuoteDraft,
    Slot,
    ToolCallRecord,
    ToolStatus,
)

__all__ = [
    "HOT_THRESHOLD",
    "VALID_ACTIONS",
    "WARM_THRESHOLD",
    "Approval",
    "ApprovalStatus",
    "Attachment",
    "AttachmentKind",
    "AuditEvent",
    "AuditEventType",
    "Booking",
    "BookingStatus",
    "BusinessProfile",
    "Channel",
    "Contact",
    "Conversation",
    "ConversationRef",
    "Decision",
    "DecisionAction",
    "HandoffSummary",
    "InboundMessage",
    "InboxStatus",
    "JobKind",
    "LeadCriteria",
    "LeadQualification",
    "Message",
    "Money",
    "Order",
    "OrderStatus",
    "OutboundMessage",
    "ProductPrice",
    "Quote",
    "QuoteDraft",
    "ScheduledJob",
    "Slot",
    "Snippet",
    "StockLevel",
    "Temperature",
    "ToolCallRecord",
    "ToolStatus",
    "temperature_for_score",
]
