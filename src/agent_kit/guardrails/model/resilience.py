"""Model stage: the loop cap, the daily call budget and a failed call.

Three things can stop the model before (or instead of) an answer:

* ``MAX_ITERATIONS`` — one turn may not go back to ``decidir`` more times than the
  loop cap, which is the same constant the graph routes on;
* ``max_model_calls_per_day`` (default 2000) — a call counter for the day, the cheapest
  stand-in for a spend guard when the provider bills per token;
* a call that timed out or raised — ``llm_timeout_seconds`` (default 30) is enforced by
  :class:`DeciderGuard`, which reports the failure here.

Every one of them degrades to a ``handoff`` with a ``critical`` audit event and the
business ``fallback_reply``, so the customer always reads something in the business's
own words and a person can take over.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from agent_kit.agent.decider import Decider, DecisionContext, ReplyComposer, fallback_reply
from agent_kit.domain.decision import Decision
from agent_kit.guardrails.base import GuardrailDecision, handoff, permit
from agent_kit.guardrails.context import GuardrailContext
from agent_kit.guardrails.loader import GuardrailsConfig
from agent_kit.guardrails.model.loop_cap import MAX_ITERATIONS
from agent_kit.guardrails.registry import GuardrailPipeline

#: Name of the guardrail, also the ``guardrail`` key of its audit events.
MODEL_RESILIENCE = "model_resilience"

#: Reason recorded when a turn spent its loop budget.
LOOP_CAP_REACHED = "loop_cap"

#: Reason recorded when the day's model call budget is spent.
DAILY_CALL_CAP = "model_calls_per_day"

#: Reason recorded when a model call did not answer in time.
MODEL_TIMEOUT = "model_timeout"

#: Reason recorded when a model call raised.
MODEL_ERROR = "model_error"


class ModelResilience:
    """Model stage: cap the calls, and audit the failure that already happened."""

    name = MODEL_RESILIENCE

    def __init__(
        self,
        *,
        max_calls_per_turn: int = MAX_ITERATIONS,
        max_calls_per_day: int = 2000,
    ) -> None:
        self.max_calls_per_turn = max_calls_per_turn
        self.max_calls_per_day = max_calls_per_day

    async def evaluate(self, context: GuardrailContext) -> GuardrailDecision:
        """Hold the call when a budget or the previous attempt says so."""
        if context.model_calls_this_turn >= self.max_calls_per_turn:
            return handoff(self.name, LOOP_CAP_REACHED, severity="critical")
        if context.model_calls_today >= self.max_calls_per_day:
            return handoff(self.name, DAILY_CALL_CAP, severity="critical")
        if context.model_failure == "timeout":
            return handoff(self.name, MODEL_TIMEOUT, severity="critical")
        if context.model_failure is not None:
            return handoff(self.name, MODEL_ERROR, severity="critical")
        return permit(
            self.name,
            reason=f"calls {context.model_calls_today}/{self.max_calls_per_day}",
        )

    def failure(self, kind: str) -> GuardrailDecision:
        """The decision for a call that timed out (``timeout``) or raised (``error``)."""
        if kind == "timeout":
            return handoff(self.name, MODEL_TIMEOUT, severity="critical")
        return handoff(self.name, MODEL_ERROR, severity="critical")


class DeciderGuard:
    """Wraps the decider's model calls with a timeout, the loop cap and the day budget.

    It satisfies :class:`~agent_kit.agent.decider.Decider` (and
    :class:`~agent_kit.agent.decider.ReplyComposer`) so the graph keeps calling the same
    object. Every call is preceded by the model stage, and a timeout, an exception or an
    exhausted budget degrades to a handoff carrying the business ``fallback_reply``.
    """

    def __init__(
        self,
        decider: Decider,
        *,
        pipeline: GuardrailPipeline,
        config: GuardrailsConfig,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._decider = decider
        self._pipeline = pipeline
        self._resilience = ModelResilience(
            max_calls_per_turn=MAX_ITERATIONS,
            max_calls_per_day=config.max_model_calls_per_day,
        )
        self._timeout = config.llm_timeout_seconds
        self._clock = clock or (lambda: datetime.now(UTC))
        self._calls_this_turn = 0
        self._calls_today = 0
        self._day = self._clock().date()

    @property
    def composer(self) -> ReplyComposer | None:
        """The wrapped decider as a reply composer, when it is one."""
        return self._decider if isinstance(self._decider, ReplyComposer) else None

    # --- counters ---------------------------------------------------------

    def start_turn(self) -> None:
        """Reset the per-turn counter (``AgentService`` calls it per handler run)."""
        self._calls_this_turn = 0

    @property
    def calls_this_turn(self) -> int:
        """Model decisions spent by the current turn."""
        return self._calls_this_turn

    @property
    def calls_today(self) -> int:
        """Model decisions spent today."""
        return self._calls_today

    # --- calls ------------------------------------------------------------

    async def decide(self, state: Any, context: DecisionContext) -> Decision:
        """Ask the decider, or degrade to a handoff when the model may not answer."""
        held = await self._pipeline.run("model", self._context(state, context))
        if held.stopped:
            return _degraded(context, held.reason)
        self._spend_call()
        try:
            return await asyncio.wait_for(
                self._decider.decide(state, context), timeout=self._timeout
            )
        except TimeoutError:
            return await self._failed(state, context, "timeout")
        except Exception:
            return await self._failed(state, context, "error")

    async def compose(self, state: Any, context: DecisionContext) -> str:
        """Write the reply, or fall back to the business text when the model may not."""
        held = await self._pipeline.run("model", self._context(state, context))
        if held.stopped:
            return fallback_reply(context.business)
        self._spend_call(turn=False)
        composer = self.composer
        if composer is None:
            return fallback_reply(context.business)
        try:
            answer = await asyncio.wait_for(composer.compose(state, context), timeout=self._timeout)
        except TimeoutError:
            await self._record_failure(state, context, "timeout")
            return fallback_reply(context.business)
        except Exception:
            await self._record_failure(state, context, "error")
            return fallback_reply(context.business)
        return str(answer)

    # --- internals --------------------------------------------------------

    def _spend_call(self, *, turn: bool = True) -> None:
        """Count one call, rolling the daily counter over at midnight.

        ``turn=False`` counts a reply composition: the loop cap bounds the decisions of a
        turn (``decidir``), and the graph runs the composer at most once per turn.
        """
        today = self._clock().date()
        if today != self._day:
            self._day = today
            self._calls_today = 0
        if turn:
            self._calls_this_turn += 1
        self._calls_today += 1

    def _context(self, state: Any, context: DecisionContext) -> GuardrailContext:
        """The model-stage snapshot of this call."""
        conversation = state.get("conversation")
        return GuardrailContext(
            conversation=conversation,
            now=self._clock(),
            business=context.business,
            model_calls_this_turn=self._calls_this_turn,
            model_calls_today=self._calls_today,
        )

    async def _failed(self, state: Any, context: DecisionContext, kind: str) -> Decision:
        """Audit a failed call and degrade to a handoff with the business fallback text."""
        await self._record_failure(state, context, kind)
        return _degraded(context, MODEL_TIMEOUT if kind == "timeout" else MODEL_ERROR)

    async def _record_failure(self, state: Any, context: DecisionContext, kind: str) -> None:
        snapshot = self._context(state, context)
        await self._pipeline.record("model", snapshot, self._resilience.failure(kind))


def _degraded(context: DecisionContext, reason: str) -> Decision:
    """The handoff decision used when the model cannot answer this turn."""
    return Decision(
        action="handoff",
        reasoning=f"guardrail {reason}: the model is unavailable this turn",
        reply=fallback_reply(context.business),
        delegate="human",
    )


__all__ = [
    "DAILY_CALL_CAP",
    "LOOP_CAP_REACHED",
    "MODEL_ERROR",
    "MODEL_RESILIENCE",
    "MODEL_TIMEOUT",
    "DeciderGuard",
    "ModelResilience",
]
