"""The pipeline: stage order, stop at the first block/handoff, one audit event per decision."""

from __future__ import annotations

from tests.contract.support import MemoryAuditLog
from tests.unit.guardrails.support import context

from agent_kit.domain import AuditEventType
from agent_kit.guardrails.base import (
    GuardrailDecision,
    block,
    handoff,
    modify,
    permit,
)
from agent_kit.guardrails.context import GuardrailContext
from agent_kit.guardrails.registry import GuardrailPipeline


class ScriptedGuardrail:
    """A guardrail that always answers the same decision and counts its calls."""

    def __init__(self, name: str, decision: GuardrailDecision | None = None) -> None:
        self.name = name
        self.decision = decision
        self.calls: list[GuardrailContext] = []

    async def evaluate(self, guardrail_context: GuardrailContext) -> GuardrailDecision:
        self.calls.append(guardrail_context)
        return self.decision or permit(self.name)


def pipeline_with(*guardrails: ScriptedGuardrail, stage: str = "inbound") -> GuardrailPipeline:
    pipeline = GuardrailPipeline(MemoryAuditLog())
    for guardrail in guardrails:
        pipeline.register(stage, guardrail)  # type: ignore[arg-type]
    return pipeline


def guardrail_events(port: MemoryAuditLog) -> list[dict[str, object]]:
    return [event.data for event in port.events if event.type is AuditEventType.GUARDRAIL]


async def test_every_decision_is_audited_with_the_four_documented_keys() -> None:
    port = MemoryAuditLog()
    pipeline = GuardrailPipeline(port)
    pipeline.register("inbound", ScriptedGuardrail("first", permit("first", reason="ok")))

    outcome = await pipeline.run("inbound", context())

    assert [decision.action for decision in outcome.decisions] == ["permit"]
    assert guardrail_events(port) == [
        {"guardrail": "first", "action": "permit", "reason": "ok", "severity": "info"}
    ]
    assert port.events[0].type is AuditEventType.GUARDRAIL
    assert port.events[0].conversation == context().conversation


async def test_the_stage_stops_at_the_first_block() -> None:
    first = ScriptedGuardrail("blocker", block("blocker", "blocked_contact"))
    second = ScriptedGuardrail("never")

    outcome = await pipeline_with(first, second).run("inbound", context())

    assert outcome.stopped is True
    assert outcome.action == "block"
    assert outcome.guardrail == "blocker"
    assert outcome.reason == "blocked_contact"
    assert second.calls == []
    assert [decision.guardrail for decision in outcome.decisions] == ["blocker"]


async def test_the_stage_stops_at_the_first_handoff_too() -> None:
    first = ScriptedGuardrail("passer", permit("passer"))
    second = ScriptedGuardrail("escalator", handoff("escalator", "rate_limit", severity="warning"))
    third = ScriptedGuardrail("never")

    outcome = await pipeline_with(first, second, third).run("inbound", context())

    assert outcome.stopped is True
    assert outcome.action == "handoff"
    assert outcome.reason == "rate_limit"
    assert outcome.severity == "warning"
    assert len(third.calls) == 0


async def test_guardrails_run_in_registration_order_and_only_for_their_stage() -> None:
    calls: list[str] = []

    class Recorder(ScriptedGuardrail):
        async def evaluate(self, guardrail_context: GuardrailContext) -> GuardrailDecision:
            calls.append(self.name)
            return await super().evaluate(guardrail_context)

    pipeline = GuardrailPipeline(MemoryAuditLog())
    pipeline.register("outbound", Recorder("outbound-one"))
    pipeline.register("inbound", Recorder("inbound-one"))
    pipeline.register("inbound", Recorder("inbound-two"))

    await pipeline.run("inbound", context())

    assert calls == ["inbound-one", "inbound-two"]
    assert pipeline.registered()["inbound"] == ("inbound-one", "inbound-two")
    assert pipeline.registered()["model"] == ()


async def test_modify_threads_the_new_payload_to_the_next_guardrail() -> None:
    seen: list[str | None] = []

    class Watcher(ScriptedGuardrail):
        async def evaluate(self, guardrail_context: GuardrailContext) -> GuardrailDecision:
            seen.append(guardrail_context.reply)
            return permit(self.name)

    pipeline = GuardrailPipeline(MemoryAuditLog())
    pipeline.register("outbound", Watcher("before"))
    pipeline.register(
        "outbound", ScriptedGuardrail("trimmer", modify("trimmer", "too_long", modified="short"))
    )
    pipeline.register("outbound", Watcher("after"))

    outcome = await pipeline.run("outbound", context(text=None, reply="a much longer reply"))

    assert seen == ["a much longer reply", "short"]
    assert outcome.stopped is False
    assert outcome.action == "modify"
    assert outcome.guardrail == "trimmer"
    assert outcome.modified == "short"


async def test_a_modify_without_a_payload_still_reports_the_decision() -> None:
    pipeline = pipeline_with(
        ScriptedGuardrail("honesty", modify("honesty", "honesty_denial", modified=None)),
        stage="outbound",
    )

    outcome = await pipeline.run("outbound", context(text=None, reply="no soy un bot"))

    assert outcome.stopped is False
    assert outcome.action == "modify"
    assert outcome.reason == "honesty_denial"
    assert outcome.modified is None


async def test_a_decision_without_a_name_is_recorded_under_the_registered_one() -> None:
    port = MemoryAuditLog()
    pipeline = GuardrailPipeline(port)
    pipeline.register(
        "inbound", ScriptedGuardrail("named-later", GuardrailDecision(action="permit"))
    )

    await pipeline.run("inbound", context())

    assert guardrail_events(port)[0]["guardrail"] == "named-later"


async def test_an_empty_stage_permits_and_audits_nothing() -> None:
    port = MemoryAuditLog()

    outcome = await GuardrailPipeline(port).run("tool", context())

    assert outcome.stopped is False
    assert outcome.action == "permit"
    assert outcome.decisions == ()
    assert port.events == []


async def test_a_run_recorder_keeps_the_events_in_the_turn_buffer() -> None:
    from agent_kit.observability.recorder import reset_recorder, use_recorder

    port = MemoryAuditLog()
    recorder = _recorder(port)
    token = use_recorder(recorder)
    try:
        await pipeline_with(ScriptedGuardrail("one")).run("inbound", context())
    finally:
        reset_recorder(token)

    assert [event.data["guardrail"] for event in recorder.events] == ["one"]
    assert [event.data["guardrail"] for event in port.events] == ["one"]


def _recorder(port: MemoryAuditLog):  # type: ignore[no-untyped-def]
    from agent_kit.observability.recorder import AuditRecorder

    return AuditRecorder(port)
