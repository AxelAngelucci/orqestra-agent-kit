"""Notifier port: alerts to the humans running the business."""

from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class Notifier(Protocol):
    """Out-of-band notifications for handoffs, approvals and failures."""

    async def notify(self, recipient: str, text: str, link: str | None = None) -> None:
        """Send ``text`` to ``recipient`` (email address, phone, channel id...)."""
        ...


__all__ = ["Notifier"]
