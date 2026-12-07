"""The guardrail pipeline: four stages, in order, over one audit sink.

``GuardrailPipeline.run(stage, context)`` calls the guardrails registered at that
stage in registration order and stops at the first ``block`` or ``handoff``. Every
decision — including the ``permit`` ones — is written to the audit sink as an event
of type ``guardrail``, so a conversation's trail answers "which rules looked at this
turn and what did they say".

A ``modify`` decision replaces the payload that the next guardrail of the same stage
sees: the outbound stage hands the reply text from the honesty rule to the length cap
that way.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from agent_kit.guardrails.base import (
    BLOCK,
    HANDOFF,
    MODIFY,
    PERMIT,
    STAGES,
    DecisionAction,
    Guardrail,
    GuardrailDecision,
    Stage,
    guardrail_event,
)
from agent_kit.guardrails.context import GuardrailContext
from agent_kit.observability.recorder import peek_recorder
from agent_kit.ports.audit import AuditLog


@dataclass(frozen=True, slots=True)
class GuardrailOutcome:
    """What one stage decided for a turn."""

    stage: Stage
    decisions: tuple[GuardrailDecision, ...] = ()
    stopped_by: GuardrailDecision | None = None
    modified_by: GuardrailDecision | None = None
    modified: Any = None

    @property
    def stopped(self) -> bool:
        """Whether a ``block`` or ``handoff`` ended the stage."""
        return self.stopped_by is not None

    @property
    def action(self) -> DecisionAction:
        """The action that shaped the turn: the stopping one, the modifying one, or ``permit``."""
        decisive = self.stopped_by or self.modified_by
        return decisive.action if decisive is not None else PERMIT

    @property
    def guardrail(self) -> str:
        """Name of the guardrail behind :attr:`action` (empty when nothing decided)."""
        decisive = self.stopped_by or self.modified_by
        return decisive.guardrail if decisive is not None else ""

    @property
    def reason(self) -> str:
        """Reason behind :attr:`action` (empty when nothing decided)."""
        decisive = self.stopped_by or self.modified_by
        return decisive.reason if decisive is not None else ""

    @property
    def severity(self) -> str:
        """Severity behind :attr:`action` (``info`` when nothing decided)."""
        decisive = self.stopped_by or self.modified_by
        return decisive.severity if decisive is not None else "info"


class GuardrailPipeline:
    """The registered guardrails, grouped by the stage that runs them."""

    def __init__(self, audit: AuditLog) -> None:
        self._audit = audit
        self._stages: dict[Stage, list[Guardrail]] = {stage: [] for stage in STAGES}

    def register(self, stage: Stage, guardrail: Guardrail) -> None:
        """Append ``guardrail`` to ``stage`` (registration order is evaluation order)."""
        self._stages[stage].append(guardrail)

    def registered(self) -> dict[Stage, tuple[str, ...]]:
        """The guardrail names of every stage, in evaluation order."""
        return {
            stage: tuple(guardrail.name for guardrail in guardrails)
            for stage, guardrails in self._stages.items()
        }

    async def run(self, stage: Stage, context: GuardrailContext) -> GuardrailOutcome:
        """Run ``stage`` over ``context``, recording and threading every decision."""
        current = context
        decisions: list[GuardrailDecision] = []
        stopped_by: GuardrailDecision | None = None
        modified_by: GuardrailDecision | None = None
        modified: Any = None
        for guardrail in self._stages[stage]:
            decision = _named(guardrail, await guardrail.evaluate(current))
            await self.record(stage, current, decision)
            decisions.append(decision)
            if decision.stops:
                stopped_by = decision
                break
            if decision.action == MODIFY:
                modified_by = decision
                if decision.modified is not None:
                    modified = decision.modified
                    if isinstance(decision.modified, str):
                        current = replace(current, reply=decision.modified)
        return GuardrailOutcome(
            stage=stage,
            decisions=tuple(decisions),
            stopped_by=stopped_by,
            modified_by=modified_by,
            modified=modified,
        )

    async def record(
        self, stage: Stage, context: GuardrailContext, decision: GuardrailDecision
    ) -> GuardrailDecision:
        """Write one decision to the audit sink and return it.

        ``stage`` lets a caller record a decision it produced outside :meth:`run` (the
        model guard does that when a call times out). The payload keeps the four
        documented keys: the guardrail name already says which stage the rule belongs to.
        """
        del stage
        recorder = peek_recorder()
        if recorder is not None:
            await recorder.record(guardrail_event(context.conversation, decision))
        else:
            await self._audit.record(guardrail_event(context.conversation, decision))
        return decision


def _named(guardrail: Guardrail, decision: GuardrailDecision) -> GuardrailDecision:
    """Trust the registered name, so one guardrail cannot audit another one's rule."""
    if decision.guardrail:
        return decision
    return replace(decision, guardrail=guardrail.name)


__all__ = [
    "BLOCK",
    "HANDOFF",
    "MODIFY",
    "PERMIT",
    "GuardrailOutcome",
    "GuardrailPipeline",
]
