"""The model stage: the loop cap, the daily budget and a call that fails."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from tests.contract.support import MemoryAuditLog
from tests.unit.agent.support import BUSINESS, ScriptedDecider, qualification, ref

from agent_kit.agent.decider import DecisionContext
from agent_kit.domain import Decision
from agent_kit.guardrails.context import GuardrailContext
from agent_kit.guardrails.loader import GuardrailsConfig
from agent_kit.guardrails.model.loop_cap import MAX_ITERATIONS
from agent_kit.guardrails.model.resilience import (
    DAILY_CALL_CAP,
    LOOP_CAP_REACHED,
    MODEL_ERROR,
    MODEL_TIMEOUT,
    DeciderGuard,
    ModelResilience,
)
from agent_kit.guardrails.registry import GuardrailPipeline


def context(**extra: Any) -> GuardrailContext:
    return GuardrailContext(
        conversation=ref(), now=datetime(2026, 1, 15, 12, 0, tzinfo=UTC), **extra
    )


def decision_context() -> DecisionContext:
    return DecisionContext(business=BUSINESS, qualification=qualification())


def state() -> dict[str, Any]:
    return {"conversation": ref(), "messages": [], "iteration": 0}


class TestModelResilience:
    async def test_under_every_budget_the_call_is_permitted(self) -> None:
        decision = await ModelResilience(max_calls_per_turn=4, max_calls_per_day=10).evaluate(
            context(model_calls_this_turn=1, model_calls_today=3)
        )

        assert decision.action == "permit"
        assert decision.guardrail == "model_resilience"

    async def test_the_loop_cap_is_a_critical_handoff(self) -> None:
        decision = await ModelResilience(max_calls_per_turn=MAX_ITERATIONS).evaluate(
            context(model_calls_this_turn=MAX_ITERATIONS)
        )

        assert decision.action == "handoff"
        assert decision.reason == LOOP_CAP_REACHED
        assert decision.severity == "critical"

    async def test_the_daily_budget_is_a_critical_handoff(self) -> None:
        decision = await ModelResilience(max_calls_per_day=10).evaluate(
            context(model_calls_today=10)
        )

        assert decision.action == "handoff"
        assert decision.reason == DAILY_CALL_CAP
        assert decision.severity == "critical"

    async def test_a_timed_out_call_is_a_critical_handoff(self) -> None:
        decision = await ModelResilience().evaluate(context(model_failure="timeout"))

        assert decision.action == "handoff"
        assert decision.reason == MODEL_TIMEOUT
        assert decision.severity == "critical"

    async def test_a_raised_call_is_a_critical_handoff(self) -> None:
        decision = await ModelResilience().evaluate(context(model_failure="error"))

        assert decision.action == "handoff"
        assert decision.reason == MODEL_ERROR

    def test_failure_decisions_are_named_after_the_kind(self) -> None:
        guard = ModelResilience()

        assert guard.failure("timeout").reason == MODEL_TIMEOUT
        assert guard.failure("error").reason == MODEL_ERROR


@dataclass
class SlowDecider:
    """A decider whose model call never answers in time."""

    delay: float = 5.0
    calls: int = 0

    async def decide(self, state: dict[str, Any], context: DecisionContext) -> Decision:
        self.calls += 1
        await asyncio.sleep(self.delay)
        return Decision(action="respond", reasoning="late", reply="tarde")


@dataclass
class BrokenDecider:
    """A decider whose model call raises."""

    calls: int = 0

    async def decide(self, state: dict[str, Any], context: DecisionContext) -> Decision:
        self.calls += 1
        raise RuntimeError("provider down")


@dataclass
class CountingDecider:
    """A decider that answers immediately and records how many calls it received."""

    reply: str = "Hola"
    calls: list[int] = field(default_factory=list)

    async def decide(self, state: dict[str, Any], context: DecisionContext) -> Decision:
        self.calls.append(len(self.calls) + 1)
        return Decision(action="respond", reasoning="answered", reply=self.reply)

    async def compose(self, state: dict[str, Any], context: DecisionContext) -> str:
        self.calls.append(len(self.calls) + 1)
        return self.reply


def guard_for(decider: Any, *, port: MemoryAuditLog, **limits: Any) -> DeciderGuard:
    config = GuardrailsConfig(**limits)
    pipeline = GuardrailPipeline(port)
    pipeline.register("model", ModelResilience(max_calls_per_day=config.max_model_calls_per_day))
    return DeciderGuard(decider, pipeline=pipeline, config=config)


def guardrail_events(port: MemoryAuditLog) -> list[dict[str, Any]]:
    from agent_kit.domain import AuditEventType

    return [event.data for event in port.events if event.type is AuditEventType.GUARDRAIL]


class TestDeciderGuard:
    async def test_a_call_that_answers_goes_through(self) -> None:
        decider = CountingDecider()
        guard = guard_for(decider, port=MemoryAuditLog())

        decision = await guard.decide(state(), decision_context())

        assert decision.action == "respond"
        assert decision.reply == "Hola"
        assert len(decider.calls) == 1
        assert guard.calls_today == 1
        assert guard.calls_this_turn == 1

    async def test_a_timeout_degrades_to_a_handoff_with_the_fallback_reply(self) -> None:
        port = MemoryAuditLog()
        decider = SlowDecider(delay=5.0)
        guard = guard_for(decider, port=port, llm_timeout_seconds=0.01)

        decision = await guard.decide(state(), decision_context())

        assert decider.calls == 1
        assert decision.action == "handoff"
        assert decision.delegate == "human"
        assert decision.reply == BUSINESS.extra["fallback_reply"]
        events = guardrail_events(port)
        assert events[-1] == {
            "guardrail": "model_resilience",
            "action": "handoff",
            "reason": MODEL_TIMEOUT,
            "severity": "critical",
        }

    async def test_an_exception_degrades_to_a_handoff_and_is_audited(self) -> None:
        port = MemoryAuditLog()
        guard = guard_for(BrokenDecider(), port=port)

        decision = await guard.decide(state(), decision_context())

        assert decision.action == "handoff"
        assert decision.reply == BUSINESS.extra["fallback_reply"]
        assert guardrail_events(port)[-1]["reason"] == MODEL_ERROR

    async def test_the_per_turn_cap_stops_the_next_call(self) -> None:
        port = MemoryAuditLog()
        decider = CountingDecider()
        guard = guard_for(decider, port=port)

        decisions = [await guard.decide(state(), decision_context()) for _ in range(5)]

        assert [decision.action for decision in decisions] == [
            "respond",
            "respond",
            "respond",
            "respond",
            "handoff",
        ]
        assert len(decider.calls) == 4
        assert guardrail_events(port)[-1]["reason"] == LOOP_CAP_REACHED

    async def test_starting_a_turn_gives_the_calls_back(self) -> None:
        decider = CountingDecider()
        guard = guard_for(decider, port=MemoryAuditLog())
        for _ in range(4):
            await guard.decide(state(), decision_context())

        guard.start_turn()

        assert guard.calls_this_turn == 0
        assert (await guard.decide(state(), decision_context())).action == "respond"

    async def test_the_daily_budget_stops_the_call(self) -> None:
        port = MemoryAuditLog()
        decider = CountingDecider()
        guard = guard_for(decider, port=port, max_model_calls_per_day=1)

        first = await guard.decide(state(), decision_context())
        second = await guard.decide(state(), decision_context())

        assert first.action == "respond"
        assert second.action == "handoff"
        assert guardrail_events(port)[-1]["reason"] == DAILY_CALL_CAP
        assert len(decider.calls) == 1

    async def test_a_failed_compose_falls_back_to_the_business_text(self) -> None:
        port = MemoryAuditLog()

        @dataclass
        class BrokenComposer:
            async def decide(self, state: Any, context: DecisionContext) -> Decision:
                return Decision(action="respond", reasoning="x", reply="x")

            async def compose(self, state: Any, context: DecisionContext) -> str:
                raise RuntimeError("provider down")

        guard = guard_for(BrokenComposer(), port=port)

        text = await guard.compose(state(), decision_context())

        assert text == BUSINESS.extra["fallback_reply"]
        assert guardrail_events(port)[-1]["reason"] == MODEL_ERROR

    async def test_compose_increments_the_day_but_not_the_turn(self) -> None:
        guard = guard_for(CountingDecider(), port=MemoryAuditLog())

        await guard.compose(state(), decision_context())

        assert guard.calls_today == 1
        assert guard.calls_this_turn == 0

    async def test_a_decider_without_compose_has_no_composer(self) -> None:
        guard = guard_for(BrokenDecider(), port=MemoryAuditLog())

        assert guard.composer is None
        assert await guard.compose(state(), decision_context()) == BUSINESS.extra["fallback_reply"]

    async def test_the_wrapped_scripted_decider_still_composes(self) -> None:
        decider = ScriptedDecider(replies=["Listo"])
        guard = guard_for(decider, port=MemoryAuditLog())

        assert guard.composer is decider
        assert await guard.compose(state(), decision_context()) == "Listo"
