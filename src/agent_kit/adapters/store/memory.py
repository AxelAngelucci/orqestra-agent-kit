"""In-memory conversation, audit and approval stores (default: no database).

They are the adapters the boilerplate boots with, and they are also the reference
implementation of the ports: single process, no persistence, no migration.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, datetime
from typing import Literal

from agent_kit.domain.audit import AuditEvent, AuditEventType
from agent_kit.domain.channel import InboxStatus
from agent_kit.domain.conversation import Conversation, Message
from agent_kit.domain.handoff import Approval, ApprovalStatus
from agent_kit.domain.messages import ConversationRef


def _now() -> datetime:
    return datetime.now(UTC)


class MemoryConversationStore:
    """``ConversationStore`` held in a dictionary keyed by ``ConversationRef.key``."""

    def __init__(self) -> None:
        self.conversations: dict[str, Conversation] = {}

    async def get(self, ref: ConversationRef) -> Conversation | None:
        return self.conversations.get(ref.key)

    async def upsert(self, ref: ConversationRef) -> Conversation:
        existing = self.conversations.get(ref.key)
        if existing is None:
            existing = Conversation(ref=ref, history=(), updated_at=_now())
            self.conversations[ref.key] = existing
        return existing

    async def append_history(self, ref: ConversationRef, messages: Sequence[Message]) -> None:
        conversation = await self.upsert(ref)
        self.conversations[ref.key] = replace(
            conversation,
            history=(*conversation.history, *messages),
            updated_at=_now(),
        )

    async def list_conversations(self) -> list[Conversation]:
        """Every known conversation, ordered by storage key."""
        return [self.conversations[key] for key in sorted(self.conversations)]

    async def set_status(self, ref: ConversationRef, status: InboxStatus) -> None:
        conversation = await self.upsert(ref)
        self.conversations[ref.key] = replace(conversation, status=status, updated_at=_now())

    async def delete_older_than(self, cutoff: datetime) -> int:
        """Delete the conversations untouched since before ``cutoff`` (retention duty)."""
        stale = [
            key
            for key, conversation in self.conversations.items()
            if conversation.updated_at is not None and conversation.updated_at < cutoff
        ]
        for key in stale:
            del self.conversations[key]
        return len(stale)


class MemoryAuditLog:
    """``AuditLog`` kept in memory, with helpers for the admin views."""

    def __init__(self) -> None:
        self.events: list[AuditEvent] = []

    async def record(self, event: AuditEvent) -> None:
        self.events.append(event)

    async def read_since(
        self,
        moment: datetime,
        *,
        event_type: AuditEventType | None = None,
    ) -> list[AuditEvent]:
        """Events recorded at or after ``moment``, oldest first, optionally by type."""
        return [
            event
            for event in sorted(self.events, key=lambda recorded: (recorded.at, recorded.id))
            if event.at >= moment and (event_type is None or event.type is event_type)
        ]

    async def delete_older_than(self, cutoff: datetime) -> int:
        """Delete the events recorded before ``cutoff`` (retention duty)."""
        kept = [event for event in self.events if event.at >= cutoff]
        deleted = len(self.events) - len(kept)
        self.events = kept
        return deleted

    def query(
        self,
        *,
        conversation: ConversationRef | None = None,
        event_type: AuditEventType | None = None,
    ) -> list[AuditEvent]:
        """Events in recording order, optionally filtered by conversation and type."""
        return [
            event
            for event in self.events
            if (conversation is None or event.conversation.key == conversation.key)
            and (event_type is None or event.type is event_type)
        ]

    def for_conversation(
        self,
        conversation: ConversationRef,
        *,
        event_type: AuditEventType | None = None,
    ) -> list[AuditEvent]:
        """Shorthand for ``query(conversation=...)``."""
        return self.query(conversation=conversation, event_type=event_type)


class MemoryApprovalStore:
    """``ApprovalStore`` kept in memory; ``pending`` feeds ``/admin/approvals``."""

    def __init__(self) -> None:
        self.approvals: dict[str, Approval] = {}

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
        approval = self._require(approval_id)
        decided = replace(
            approval,
            status=ApprovalStatus(status),
            decided_by=decided_by,
        )
        self.approvals[approval_id] = decided
        return decided

    def pending(self) -> list[Approval]:
        """Approvals still waiting for a human, in creation order."""
        return [
            approval
            for approval in self.approvals.values()
            if approval.status is ApprovalStatus.PENDING
        ]

    def _require(self, approval_id: str) -> Approval:
        try:
            return self.approvals[approval_id]
        except KeyError:
            raise LookupError(f"unknown approval: {approval_id}") from None


__all__ = ["MemoryApprovalStore", "MemoryAuditLog", "MemoryConversationStore"]
