"""Retention: how long the audit trail and the transcripts live.

``retention_days`` (365 by default) is a business rule, so it is stated as a guardrail:
:class:`Retention` computes the cutoff and asks :class:`RetentionPruner` to delete what
is older. The worker runs it once a day.

Stores expose deletion as an optional capability (``delete_older_than``), and an in-
memory store has nothing durable to prune. The pruner therefore uses the optional
capability: a sink that exposes ``delete_older_than(cutoff)`` is pruned, any other sink
is reported as skipped. That keeps the rule working with the Postgres adapters (where it
matters) without widening a port for the in-memory ones.
"""

from __future__ import annotations

import inspect
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from agent_kit.guardrails.base import GuardrailDecision, permit
from agent_kit.guardrails.context import GuardrailContext
from agent_kit.guardrails.loader import DEFAULT_RETENTION_DAYS

#: Name of the rule, also the ``guardrail`` key when it is audited.
RETENTION = "retention"


@dataclass(frozen=True, slots=True)
class RetentionReport:
    """What one prune did: the cutoff, the deleted rows and the sinks it had to skip."""

    cutoff: datetime
    deleted_audit: int = 0
    deleted_transcripts: int = 0
    skipped: tuple[str, ...] = ()

    @property
    def deleted(self) -> int:
        """Every row this prune deleted."""
        return self.deleted_audit + self.deleted_transcripts


class RetentionPruner:
    """Delete audit events and transcripts older than ``retention_days``.

    Args:
        retention_days: how many days are kept (``retention_days`` in the YAML file).
        audit: the audit sink; pruned when it exposes ``delete_older_than``.
        store: the conversation store; pruned when it exposes ``delete_older_than``.
    """

    def __init__(
        self,
        *,
        retention_days: int = DEFAULT_RETENTION_DAYS,
        audit: object | None = None,
        store: object | None = None,
    ) -> None:
        self.retention_days = retention_days
        self._audit = audit
        self._store = store

    async def prune(self, now: datetime) -> RetentionReport:
        """Delete what is older than the cutoff and report the counts it observed."""
        cutoff = now - timedelta(days=self.retention_days)
        skipped: list[str] = []
        deleted_audit = await _delete_older_than(self._audit, cutoff, "audit", skipped)
        deleted_transcripts = await _delete_older_than(self._store, cutoff, "store", skipped)
        return RetentionReport(
            cutoff=cutoff,
            deleted_audit=deleted_audit,
            deleted_transcripts=deleted_transcripts,
            skipped=tuple(skipped),
        )


class Retention:
    """The retention rule: prune once a day and report what it did."""

    name = RETENTION

    def __init__(self, pruner: RetentionPruner) -> None:
        self._pruner = pruner

    @property
    def retention_days(self) -> int:
        """The configured window, in days."""
        return self._pruner.retention_days

    async def apply(self, now: datetime) -> RetentionReport:
        """Run the prune for ``now`` (the worker calls this once a day)."""
        return await self._pruner.prune(now)

    async def evaluate(self, context: GuardrailContext) -> GuardrailDecision:
        """Guardrail shape for the maintenance rule: it always permits the turn."""
        report = await self.apply(context.now)
        reason = "pruned" if report.deleted else "nothing_to_prune"
        return permit(self.name, reason=reason)


async def _delete_older_than(
    sink: object | None,
    cutoff: datetime,
    name: str,
    skipped: list[str],
) -> int:
    """Call the optional capability when the sink has it, otherwise record a skip."""
    delete = getattr(sink, "delete_older_than", None)
    if sink is None or not callable(delete):
        skipped.append(name)
        return 0
    result: Any = delete(cutoff)
    if inspect.isawaitable(result):
        result = await result
    return int(result) if isinstance(result, int) else 0


__all__ = [
    "RETENTION",
    "Retention",
    "RetentionPruner",
    "RetentionReport",
]
