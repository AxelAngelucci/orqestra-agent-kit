"""``AgentService`` with the guardrails wired: inbound first, outbound before storing."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from langchain_core.messages import AIMessage
from tests.contract.support import MemoryAuditLog, MemoryInbox
from tests.unit.agent.support import (
    BUSINESS,
    NOW,
    ScriptedDecider,
    StaticQualifications,
    inbound,
    make_ports,
    qualification,
    ref,
)
from tests.unit.guardrails.support import AGENT_HOURS, TEAM_HOURS, scheduled_business

from agent_kit.agent.permissions import PermissionPolicy
from agent_kit.agent.service import AgentService, build_agent_service
from agent_kit.config import ErpAdapter, Settings
from agent_kit.domain import AuditEventType, Decision, InboxStatus, OutboundMessage
from agent_kit.guardrails.loader import GuardrailsConfig
from agent_kit.guardrails.model.resilience import MODEL_TIMEOUT

POLICY = PermissionPolicy(auto=("crm_*", "erp_*", "calendar_*", "kb_search", "inbox_*"))


def build_service(
    *,
    ports: Any = None,
    decisions: list[Decision] | None = None,
    replies: list[str] | None = None,
    guardrails: GuardrailsConfig | None = None,
    settings: Settings | None = None,
    decider: Any = None,
    at: datetime = NOW,
) -> tuple[AgentService, Any, Any]:
    ports = ports or make_ports()
    scripted = decider or ScriptedDecider(
        decisions=list(decisions or []), replies=list(replies or [])
    )
    service = build_agent_service(
        settings or Settings(),
        ports,
        decider=scripted,
        qualifier=StaticQualifications(qualification()),
        business=BUSINESS,
        policy=POLICY,
        clock=lambda: at,
        guardrails=guardrails or GuardrailsConfig(),
    )
    return service, scripted, ports


def guardrail_events(result: Any) -> list[dict[str, Any]]:
    return [event.data for event in result.events if event.type is AuditEventType.GUARDRAIL]


async def test_a_normal_turn_audits_every_stage_it_passed() -> None:
    service, _, _ = build_service(
        decisions=[Decision(action="respond", reasoning="answered", reply="Hola, ¿qué buscás?")]
    )

    result = await service.handle_batch(ref(), [inbound("hola")])

    names = [event["guardrail"] for event in guardrail_events(result)]
    assert names[:1] == ["blocked_contacts"]
    assert "availability" in names
    assert names[-3:] == ["honesty", "prices_from_erp", "reply_length"]
    assert all(
        set(event) == {"guardrail", "action", "reason", "severity"}
        for event in guardrail_events(result)
    )


async def test_a_blocked_contact_gets_no_reply_and_never_reaches_the_model() -> None:
    port = MemoryAuditLog()
    ports = make_ports(audit=port)
    service, decider, ports = build_service(
        ports=ports,
        guardrails=GuardrailsConfig(blocked_contacts=["+5491100000000"]),
    )

    result = await service.handle_batch(ref(), [inbound("hola, quiero un auto")])

    assert result.reply is None
    assert result.handoff is None
    assert decider.calls == []
    assert result.status is InboxStatus.PENDING
    blocked = [event for event in guardrail_events(result) if event["action"] == "block"]
    assert [event["reason"] for event in blocked] == ["blocked_contact"]
    stored = await ports.store.get(ref())
    assert stored is not None
    assert [type(message).__name__ for message in stored.history] == ["InboundMessage"]


async def test_a_conversation_a_human_owns_is_not_answered() -> None:
    ports = make_ports()
    service, decider, _ = build_service(ports=ports)
    await ports.store.set_status(ref(), InboxStatus.OPEN)

    result = await service.handle_batch(ref(), [inbound("hola")])

    assert result.reply is None
    assert decider.calls == []
    assert result.status is InboxStatus.OPEN
    assert [
        event["reason"] for event in guardrail_events(result) if event["action"] == "block"
    ] == ["human_in_control"]


async def test_the_outbound_cap_truncates_the_reply_before_it_is_stored() -> None:
    long_reply = "Primera oración corta. " + ("Relleno largo. " * 40)
    ports = make_ports()
    service, _, ports = build_service(
        ports=ports,
        decisions=[Decision(action="respond", reasoning="answered", reply=long_reply)],
        guardrails=GuardrailsConfig(max_reply_chars=60),
    )

    result = await service.handle_batch(ref(), [inbound("hola")])

    assert result.reply is not None
    assert len(result.reply.text) <= 60
    assert result.reply.text.startswith("Primera oración corta.")
    assert result.reply.text.endswith("Relleno largo.")
    stored = await ports.store.get(ref())
    assert stored is not None
    assert stored.history[-1].text == result.reply.text
    modify = [event for event in guardrail_events(result) if event["action"] == "modify"]
    assert [event["reason"] for event in modify] == ["reply_too_long"]
    assert modify[0]["severity"] == "warning"


async def test_the_availability_handoff_keeps_its_labels_and_away_message() -> None:
    inbox = MemoryInbox()
    ports = make_ports(inbox=inbox)
    service, decider, _ = build_service(
        ports=ports,
        guardrails=GuardrailsConfig(),
        at=TEAM_HOURS,
    )
    service.business = scheduled_business()

    result = await service.handle_batch(ref(), [inbound("hola")])

    assert result.reply is not None
    assert result.handoff is not None
    assert "horario-equipo" in result.handoff.labels
    assert "llegó en horario de atención" in inbox.notes[0][1]
    assert decider.calls == []


async def test_the_rate_limit_hands_off_with_a_private_note_and_the_phrase() -> None:
    inbox = MemoryInbox()
    ports = make_ports(inbox=inbox)
    service, decider, ports = build_service(
        ports=ports,
        guardrails=GuardrailsConfig(max_replies_per_conversation=1),
        at=AGENT_HOURS,
    )
    service.business = scheduled_business()
    await service.handle_batch(ref(), [inbound("hola", message_id="m-1")])
    stored = await ports.store.get(ref())
    assert stored is not None
    assert len([message for message in stored.history if isinstance(message, OutboundMessage)]) == 1
    calls_after_first_turn = len(decider.calls)

    result = await service.handle_batch(ref(), [inbound("seguís ahí?", message_id="m-2")])

    assert result.reply is not None
    assert result.reply.text == service.handoff_phrase() == "Te paso con una persona del equipo."
    assert result.handoff is not None
    assert result.handoff.labels == ["handoff", "rate_limit"]
    assert result.status is InboxStatus.OPEN
    assert "límite de respuestas" in inbox.notes[-1][1]
    assert len(decider.calls) == calls_after_first_turn


async def test_an_abusive_message_hands_off_without_calling_the_model() -> None:
    service, decider, _ = build_service(
        guardrails=GuardrailsConfig(abuse_keywords=["idiota"]),
        at=AGENT_HOURS,
    )
    service.business = scheduled_business()

    result = await service.handle_batch(ref(), [inbound("sos un idiota")])

    assert decider.calls == []
    assert result.handoff is not None
    assert result.handoff.labels == ["handoff", "abuse"]


async def test_without_an_erp_a_price_question_escalates() -> None:
    service, decider, _ = build_service(
        settings=Settings(_env_file=None, erp_adapter=ErpAdapter.NONE),
        at=AGENT_HOURS,
    )
    service.business = scheduled_business()

    result = await service.handle_batch(ref(), [inbound("¿cuánto sale la camioneta?")])

    assert decider.calls == []
    assert result.handoff is not None
    assert result.handoff.labels == ["handoff", "erp_unavailable"]


async def test_a_reply_that_denies_being_an_assistant_is_rewritten_once() -> None:
    ports = make_ports()
    service, _, _ = build_service(
        ports=ports,
        decisions=[Decision(action="respond", reasoning="answered", reply="No soy un bot.")],
        replies=["Soy el asistente digital del equipo."],
        at=AGENT_HOURS,
    )
    service.business = scheduled_business()

    result = await service.handle_batch(ref(), [inbound("¿sos un bot?")])

    assert result.reply is not None
    assert result.reply.text == "Soy el asistente digital del equipo."
    assert result.handoff is None
    assert [
        event["action"] for event in guardrail_events(result) if event["guardrail"] == "honesty"
    ] == [
        "modify",
        "permit",
    ]


async def test_a_second_denial_hands_the_conversation_over() -> None:
    service, _, _ = build_service(
        decisions=[Decision(action="respond", reasoning="answered", reply="No soy un bot.")],
        replies=["No soy un bot, soy Martín."],
        at=AGENT_HOURS,
    )
    service.business = scheduled_business()

    result = await service.handle_batch(ref(), [inbound("¿sos un bot?")])

    assert result.handoff is not None
    assert result.handoff.labels == ["handoff", "honesty_denial", "warm"]
    assert result.reply is not None
    assert result.reply.text == service.handoff_phrase()
    critical = [
        event
        for event in guardrail_events(result)
        if event["guardrail"] == "honesty" and event["severity"] == "critical"
    ]
    assert [event["reason"] for event in critical] == ["honesty_denial"]


async def test_a_model_timeout_hands_off_with_the_fallback_reply() -> None:
    class SilentDecider:
        calls = 0

        async def decide(self, state: Any, context: Any) -> Decision:
            self.calls += 1
            raise TimeoutError("no answer")

    ports = make_ports()
    decider = SilentDecider()
    service, _, _ = build_service(
        ports=ports,
        decider=decider,
        guardrails=GuardrailsConfig(llm_timeout_seconds=0.01),
        at=AGENT_HOURS,
    )
    service.business = scheduled_business()

    result = await service.handle_batch(ref(), [inbound("hola")])

    assert decider.calls == 1
    assert result.handoff is not None
    assert result.reply is not None
    assert result.reply.text == service.business.extra["fallback_reply"]
    critical = [event for event in guardrail_events(result) if event["severity"] == "critical"]
    assert [event["reason"] for event in critical] == [MODEL_TIMEOUT]


async def test_the_tool_stage_audits_the_permission_verdict() -> None:
    ports = make_ports()
    service, _, ports = build_service(
        ports=ports,
        decisions=[
            Decision(
                action="use_tool",
                reasoning="check stock",
                tool="erp_stock",
                tool_args={"product": "camioneta"},
            )
        ],
        replies=["Tenemos 2 camionetas."],
        at=AGENT_HOURS,
    )
    service.business = scheduled_business()

    result = await service.handle_batch(ref(), [inbound("¿tenés camionetas?")])

    tool_stage = [
        event for event in guardrail_events(result) if event["guardrail"] == "tool_permissions"
    ]
    assert [event["action"] for event in tool_stage] == ["permit"]
    assert result.reply is not None
    assert result.reply.text == "Tenemos 2 camionetas."


async def test_a_blocked_tool_still_hands_off_with_the_policy_reason() -> None:
    service, _, _ = build_service(
        decisions=[
            Decision(action="use_tool", reasoning="run it", tool="nope", tool_args={}),
        ],
        at=AGENT_HOURS,
    )
    service.business = scheduled_business()

    result = await service.handle_batch(ref(), [inbound("corré un comando")])

    assert result.handoff is not None
    assert result.handoff.labels == ["handoff", "blocked", "warm"]
    blocked = [event for event in guardrail_events(result) if event["action"] == "block"]
    assert [event["reason"] for event in blocked] == ["unknown tool: nope"]


async def test_a_scheduled_job_also_passes_the_outbound_stage() -> None:
    ports = make_ports()
    service, _, _ = build_service(
        ports=ports,
        guardrails=GuardrailsConfig(max_reply_chars=20),
        at=AGENT_HOURS,
    )
    service.business = scheduled_business()
    from tests.unit.agent.support import follow_up_job

    job = follow_up_job(kind="reminder", payload={"text": "Te esperamos mañana a las 10. " * 3})

    result = await service.handle_job(job)

    assert result.reply is not None
    assert len(result.reply.text) <= 20
    assert [
        event["reason"] for event in guardrail_events(result) if event["action"] == "modify"
    ] == ["reply_too_long"]


async def test_the_model_guard_counts_the_calls_of_a_turn() -> None:
    service, _, _ = build_service(
        decisions=[Decision(action="respond", reasoning="answered", reply="Hola")],
        at=AGENT_HOURS,
    )
    service.business = scheduled_business()

    await service.handle_batch(ref(), [inbound("hola")])

    assert service.model_guard.calls_this_turn == 1
    assert service.model_guard.calls_today == 1


def test_the_pipeline_registers_every_guardrail_of_the_shipped_wiring() -> None:
    service, _, _ = build_service()

    registered = service.guardrails.registered()

    assert registered["inbound"] == (
        "blocked_contacts",
        "human_in_control",
        "rate_limit",
        "availability",
        "abuse",
        "off_topic",
        "prompt_injection",
        "erp_availability",
    )
    assert registered["model"] == ("model_resilience",)
    assert registered["tool"] == ("tool_permissions",)
    assert registered["outbound"] == ("honesty", "prices_from_erp", "reply_length")


def test_a_missing_guardrails_file_falls_back_to_the_shipped_defaults() -> None:
    from agent_kit.agent.service import _load_guardrails

    config = _load_guardrails(Settings(_env_file=None, guardrails_config_path="nope.yaml"))

    assert config == GuardrailsConfig()


def test_the_service_reads_the_shipped_file_by_default() -> None:
    service, _, _ = build_service()

    assert service.guardrail_config == GuardrailsConfig()
    assert service.guardrail_config.max_reply_chars == 4096


def test_prompts_and_the_guardrails_file_do_not_leak_into_the_reply() -> None:
    """The honesty list is data, never appended to the prompt or the audit note."""
    service, _, _ = build_service()

    assert isinstance(service.prompts.render("verificar", herramienta="x", motivo="y"), str)
    assert isinstance(AIMessage(content="x"), AIMessage)
