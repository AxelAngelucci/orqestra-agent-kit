"""ApprovalStore port: human approvals for sensitive tool calls."""

from __future__ import annotations

from typing import Literal, Protocol, runtime_checkable

from agent_kit.domain.handoff import Approval


@runtime_checkable
class ApprovalStore(Protocol):
    """Pending approvals created by ``permissions`` and decided from ``/admin``."""

    async def create(self, approval: Approval) -> Approval:
        """Persist a new ``PENDING`` approval."""
        ...

    async def get(self, approval_id: str) -> Approval | None:
        """Return the approval, or ``None`` when it is unknown."""
        ...

    async def decide(
        self,
        approval_id: str,
        status: Literal["approved", "rejected"],
        decided_by: str,
    ) -> Approval:
        """Record the human decision.

        Raises:
            LookupError: when the approval id is unknown.
        """
        ...


__all__ = ["ApprovalStore"]
