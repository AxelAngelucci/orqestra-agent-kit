"""The service around the graph: branches, handoff side effects, jobs, approvals."""

from __future__ import annotations

import random
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from langchain_core.tools import StructuredTool
from tests.contract.support import MemoryCRM, MemoryInbox, MemoryScheduler
from tests.unit.agent.support import (
    BUSINESS,
    NOW,
    ScriptedDecider,
    StaticQualifications,
    contact,
    follow_up_job,
    inbound,
    make_ports,
    qualification,
    ref,
)

from agent_kit.agent.permissions import PermissionPolicy
from agent_kit.agent.service import AgentService, HandleResult, build_agent_service
from agent_kit.agent.tools import ToolRegistry, ToolSpec, build_tool_registry
from agent_kit.config import Settings
from agent_kit.domain import (
    Approval,
    ApprovalStatus,
    AuditEventType,
    BusinessProfile,
    Decision,
    InboxStatus,
    ToolStatus,
)

POLICY = PermissionPolicy(
    auto=("crm_*", "erp_*", "calendar_*", "kb_search", "inbox_*", "flaky_tool", "docs__*"),
    approval_required={"erp_create_quote": {"total": 5000}},
    blocked=("shell_exec",),
)


#: A business that names the person behind the agent and its handoff wording.
PERSONA = BusinessProfile.from_markdown(
    """---
name: Concesionaria Demo
agent_name: Martín
agent_role: del equipo de atención
handoff_phrases:
  - "Te paso con Nicolás, que ya sabe qué estás buscando."
  - "Ahora te sigue Nicolás, del equipo de ventas."
  - "Le dejo tu caso a Nicolás y te escribe en un rato."
handoff_message: "Te paso con una persona del equipo."
---

Somos una concesionaria de autos usados.
"""
)


def build_service(
    ports: Any = None,
    decisions: list[Decision] | None = None,
    replies: list[str] | None = None,
    *,
    policy: PermissionPolicy = POLICY,
    registry: ToolRegistry | None = None,
    qualifier: Any = None,
    business: BusinessProfile = BUSINESS,
) -> tuple[AgentService, ScriptedDecider, Any]:
    ports = ports or make_ports()
    decider = ScriptedDecider(decisions=list(decisions or []), replies=list(replies or []))
    service = build_agent_service(
        Settings(),
        ports,
        decider=decider,
        qualifier=qualifier or StaticQualifications(qualification()),
        business=business,
        policy=policy,
        registry=registry,
    )
    return service, decider, ports


def events_of(result: HandleResult, kind: AuditEventType) -> list[Any]:
    return [event for event in result.events if event.type is kind]


async def test_respond_branch_returns_the_reply_and_stores_it() -> None:
    service, _, ports = build_service(
        decisions=[Decision(action="respond", reasoning="answered", reply="Hola! ¿Qué buscás?")]
    )

    result = await service.handle_batch(ref(), [inbound("hola")])

    assert result.reply is not None
    assert result.reply.text == "Hola! ¿Qué buscás?"
    assert result.status is InboxStatus.PENDING
    history = ports.store.conversations[ref().key].history
    assert [type(message).__name__ for message in history] == ["InboundMessage", "OutboundMessage"]
    types = [event.type for event in result.events]
    assert AuditEventType.MESSAGE in types
    assert AuditEventType.DECISION in types
    assert AuditEventType.LATENCY in types


async def test_tool_branch_runs_the_tool_and_composes_the_reply() -> None:
    service, decider, _ports = build_service(
        decisions=[
            Decision(
                action="use_tool",
                reasoning="check stock",
                tool="erp_stock",
                tool_args={"product": "camioneta"},
            )
        ],
        replies=["Tenemos 2 camionetas."],
    )

    result = await service.handle_batch(ref(), [inbound("¿tenés camionetas?")])

    assert result.reply is not None
    assert result.reply.text == "Tenemos 2 camionetas."
    tool_events = events_of(result, AuditEventType.TOOL_CALL)
    assert [event.data["tool"] for event in tool_events] == ["erp_stock"]
    assert tool_events[0].data["status"] == ToolStatus.OK.value
    assert len(decider.calls) == 2


async def test_contexto_node_qualifies_the_lead_and_loads_the_contact() -> None:
    crm = MemoryCRM()
    await crm.upsert_contact(contact(name="Ana"))
    ports = make_ports(crm=crm)
    qualifier = StaticQualifications(qualification(score=80, stage="qualified"))
    service, decider, _ = build_service(
        ports=ports,
        decisions=[Decision(action="respond", reasoning="ok", reply="Hola Ana")],
        qualifier=qualifier,
    )

    await service.handle_batch(ref(), [inbound("busco una camioneta")])

    assert qualifier.calls
    context = decider.contexts[0]
    assert context.qualification.score == 80
    assert context.contact is not None
    assert context.contact.name == "Ana"
    assert context.business.name == BUSINESS.name


async def test_handoff_branch_touches_store_inbox_notifier_and_crm() -> None:
    crm = MemoryCRM()
    await crm.upsert_contact(contact(name="Ana"))
    inbox = MemoryInbox()
    ports = make_ports(crm=crm, inbox=inbox)
    service, _, _ = build_service(
        ports=ports,
        decisions=[Decision(action="handoff", reasoning="asked for a human", delegate="sales")],
        qualifier=StaticQualifications(qualification(score=80, stage="qualified")),
    )

    result = await service.handle_batch(ref(), [inbound("quiero hablar con una persona")])

    assert result.handoff is not None
    assert result.handoff.who == "Ana"
    assert result.status is InboxStatus.OPEN
    assert ports.store.conversations[ref().key].status is InboxStatus.OPEN
    assert inbox.statuses[ref().key] is InboxStatus.OPEN
    assert inbox.notes and "Ana" in inbox.notes[0][1]
    assert "handoff" in inbox.labels[ref().key]
    assert inbox.notifications
    assert ports.notifier.notifications
    assert crm.notes["contact-1"]
    assert crm.contacts["contact-1"].stage == "qualified"
    assert events_of(result, AuditEventType.HANDOFF)
    assert result.reply is not None
    assert result.reply.text == BUSINESS.extra["handoff_message"]


async def test_persona_node_replies_with_one_of_the_handoff_phrases() -> None:
    service, _, _ = build_service(
        business=PERSONA,
        decisions=[Decision(action="handoff", reasoning="asked for a human", delegate="sales")],
    )

    result = await service.handle_batch(ref(), [inbound("quiero hablar con alguien")])

    assert result.handoff is not None
    assert result.reply is not None
    assert result.reply.text in PERSONA.handoff_phrases
    assert result.status is InboxStatus.OPEN


def test_handoff_phrase_uses_the_injected_rng() -> None:
    service, _, _ = build_service(business=PERSONA)

    first = service.handoff_phrase(rng=random.Random(7))
    again = service.handoff_phrase(rng=random.Random(7))

    assert first in PERSONA.handoff_phrases
    assert first == again


def test_handoff_phrase_falls_back_to_the_handoff_message() -> None:
    service, _, _ = build_service()

    assert service.handoff_phrase(rng=random.Random(0)) == BUSINESS.extra["handoff_message"]


async def test_approval_branch_stores_the_approval_and_never_runs_the_tool() -> None:
    ports = make_ports()
    service, _, _ = build_service(
        ports=ports,
        decisions=[
            Decision(
                action="use_tool",
                reasoning="quote it",
                tool="erp_create_quote",
                tool_args={
                    "product": "camioneta",
                    "quantity": 1,
                    "customer_id": "cust-1",
                    "total": 25000,
                },
            )
        ],
    )

    result = await service.handle_batch(ref(), [inbound("cotizame la camioneta")])

    approvals = list(ports.approvals.approvals.values())
    assert len(approvals) == 1
    assert approvals[0].status is ApprovalStatus.PENDING
    assert approvals[0].tool == "erp_create_quote"
    assert ports.erp.quotes == []
    assert result.status is InboxStatus.OPEN
    assert events_of(result, AuditEventType.APPROVAL)
    tool_events = events_of(result, AuditEventType.TOOL_CALL)
    assert tool_events[0].data["status"] == ToolStatus.NEEDS_APPROVAL.value


async def test_blocked_tool_hands_off_and_audits_the_error() -> None:
    service, _, _ = build_service(
        decisions=[Decision(action="use_tool", reasoning="run a command", tool="shell_exec")]
    )

    result = await service.handle_batch(ref(), [inbound("corré un comando")])

    assert result.status is InboxStatus.OPEN
    errors = events_of(result, AuditEventType.ERROR)
    assert errors and "shell_exec" in errors[0].data["error"]
    assert events_of(result, AuditEventType.TOOL_CALL)[0].data["status"] == "blocked"


async def test_tool_failure_is_retried_and_then_answered() -> None:
    service, decider, _ = build_service(
        decisions=[
            Decision(
                action="use_tool",
                reasoning="unknown product",
                tool="erp_stock",
                tool_args={"product": "tractor"},
            ),
            Decision(action="respond", reasoning="explain", reply="No trabajamos tractores."),
        ]
    )

    result = await service.handle_batch(ref(), [inbound("¿tenés tractor?")])

    assert result.reply is not None
    assert result.reply.text == "No trabajamos tractores."
    statuses = [event.data["status"] for event in events_of(result, AuditEventType.TOOL_CALL)]
    assert statuses == [ToolStatus.ERROR.value]
    assert events_of(result, AuditEventType.ERROR)
    assert len(decider.calls) == 2


async def test_retry_loop_stops_at_the_iteration_cap() -> None:
    async def empty_runner(context: Any, args: Any) -> dict[str, Any]:
        del context, args
        return {}

    flaky = ToolSpec(name="flaky_tool", description="", args_schema=None, runner=empty_runner)
    registry = ToolRegistry([flaky])
    service, decider, _ = build_service(
        registry=registry,
        decisions=[
            Decision(action="use_tool", reasoning="try", tool="flaky_tool") for _ in range(10)
        ],
        replies=["No pude obtener el dato."],
    )

    result = await service.handle_batch(ref(), [inbound("probá")])

    assert decider.calls_before_exhausted <= 4
    assert result.reply is not None
    assert result.reply.text == "No pude obtener el dato."


async def test_mcp_tools_run_through_the_same_hooks() -> None:
    async def run_search(**kwargs: Any) -> str:
        del kwargs
        return "La garantía es de 3 meses."

    mcp_tool = StructuredTool.from_function(
        coroutine=run_search, name="search", description="search the docs"
    )
    service, _, _ = build_service(
        registry=build_tool_registry(make_ports()),
        decisions=[
            Decision(
                action="use_tool",
                reasoning="search docs",
                tool="docs__search",
                tool_args={"query": "garantía"},
            )
        ],
        replies=["La garantía es de 3 meses."],
    )
    service.register_mcp_tools("docs", [mcp_tool])

    result = await service.handle_batch(ref(), [inbound("¿qué garantía tiene?")])

    assert result.reply is not None
    assert events_of(result, AuditEventType.TOOL_CALL)[0].data["tool"] == "docs__search"


async def test_handle_follow_up_job_is_skipped_when_the_customer_replied() -> None:
    ports = make_ports()
    service, _, _ = build_service(ports=ports)
    await ports.store.append_history(
        ref(), [inbound("sigo interesado", at=NOW + timedelta(hours=2))]
    )
    job = follow_up_job(payload={"step_hours": 24, "scheduled_at": NOW.isoformat()})

    result = await service.handle_job(job)

    assert result.reply is None
    skipped = [event for event in result.events if event.data.get("skipped")]
    assert skipped
    assert skipped[0].data["reason"] == "customer_replied"


async def test_handle_follow_up_job_sends_the_message_and_schedules_the_next() -> None:
    scheduler = MemoryScheduler()
    ports = make_ports(scheduler=scheduler)
    service, _, _ = build_service(ports=ports)
    await ports.store.append_history(ref(), [inbound("hola", at=NOW - timedelta(days=2))])
    job = follow_up_job(payload={"step_hours": 24, "scheduled_at": NOW.isoformat()})

    result = await service.handle_job(job)

    assert result.reply is not None
    assert "{name}" not in result.reply.text
    assert scheduler.scheduled
    assert ports.store.conversations[ref().key].history[-1].text == result.reply.text


async def test_handle_reminder_job_sends_the_payload_text() -> None:
    service, _, _ = build_service()

    result = await service.handle_job(
        follow_up_job(
            kind="reminder",
            due=NOW,
            payload={"text": "Te esperamos mañana a las 10."},
        )
    )

    assert result.reply is not None
    assert result.reply.text == "Te esperamos mañana a las 10."
    assert result.status is InboxStatus.PENDING


async def test_handle_reminder_job_without_text_is_an_audited_error() -> None:
    service, _, _ = build_service()

    result = await service.handle_job(follow_up_job(kind="reminder", due=NOW))

    assert result.reply is None
    errors = events_of(result, AuditEventType.ERROR)
    assert errors and errors[0].data["code"] == "reminder_missing_text"


async def test_resume_approval_rejects_a_pending_approval() -> None:
    service, _, ports = build_service()
    await ports.approvals.create(
        Approval(id="approval-1", conversation=ref(), tool="erp_create_quote")
    )

    with pytest.raises(ValueError, match="pending"):
        await service.resume_approval("approval-1")


async def test_resume_approval_unknown_id_is_a_lookup_error() -> None:
    service, _, _ = build_service()

    with pytest.raises(LookupError, match="nope"):
        await service.resume_approval("nope")


async def test_resume_approved_approval_runs_the_tool_and_replies() -> None:
    ports = make_ports()
    service, _, _ = build_service(ports=ports, replies=["Listo, cotización creada."])
    await ports.approvals.create(
        Approval(
            id="approval-1",
            conversation=ref(),
            tool="erp_create_quote",
            args={
                "product": "camioneta",
                "quantity": 1,
                "customer_id": "cust-1",
                "total": Decimal("25000"),
            },
        )
    )
    await ports.approvals.decide("approval-1", "approved", "supervisor")

    result = await service.resume_approval("approval-1")

    assert result.reply is not None
    assert result.reply.text == "Listo, cotización creada."
    assert len(ports.erp.quotes) == 1
    assert events_of(result, AuditEventType.APPROVAL)


async def test_resume_rejected_approval_hands_the_conversation_to_a_human() -> None:
    ports = make_ports()
    service, _, _ = build_service(ports=ports)
    await ports.approvals.create(
        Approval(id="approval-1", conversation=ref(), tool="erp_create_quote")
    )
    await ports.approvals.decide("approval-1", "rejected", "supervisor")

    result = await service.resume_approval("approval-1")

    assert result.reply is None
    assert result.status is InboxStatus.OPEN
    errors = events_of(result, AuditEventType.ERROR)
    assert errors and errors[0].data["code"] == "approval_rejected"


async def test_resume_rejected_approval_touches_every_handoff_effect() -> None:
    crm = MemoryCRM()
    await crm.upsert_contact(contact(name="Ana"))
    inbox = MemoryInbox()
    ports = make_ports(crm=crm, inbox=inbox)
    service, _, _ = build_service(ports=ports)
    await ports.approvals.create(
        Approval(
            id="approval-1",
            conversation=ref(),
            tool="erp_create_quote",
            args={"total": 9000},
        )
    )
    await ports.approvals.decide("approval-1", "rejected", "ana")

    result = await service.resume_approval("approval-1")

    assert result.status is InboxStatus.OPEN
    assert ports.store.conversations[ref().key].status is InboxStatus.OPEN
    assert inbox.statuses[ref().key] is InboxStatus.OPEN
    assert inbox.notes and "rejected" in inbox.notes[0][1]
    assert "ana" in inbox.notes[0][1]
    assert "erp_create_quote" in inbox.notes[0][1]
    assert "handoff" in inbox.labels[ref().key]
    assert inbox.notifications
    summary = inbox.notifications[0][1]
    assert "Approval rejected by ana" in summary.wants
    assert "erp_create_quote" in summary.wants and "9000" in summary.wants
    assert ports.notifier.notifications
    assert crm.notes["contact-1"]
    assert events_of(result, AuditEventType.HANDOFF)


async def test_resume_approved_call_that_fails_also_hands_off() -> None:
    async def failing_runner(context: Any, args: Any) -> dict[str, Any]:
        del context, args
        raise RuntimeError("erp exploded")

    failing = ToolSpec(name="flaky_tool", description="", args_schema=None, runner=failing_runner)
    crm = MemoryCRM()
    await crm.upsert_contact(contact(name="Ana"))
    inbox = MemoryInbox()
    ports = make_ports(crm=crm, inbox=inbox)
    service, _, _ = build_service(ports=ports, registry=ToolRegistry([failing]))
    await ports.approvals.create(Approval(id="approval-1", conversation=ref(), tool="flaky_tool"))
    await ports.approvals.decide("approval-1", "approved", "supervisor")

    result = await service.resume_approval("approval-1")

    assert result.status is InboxStatus.OPEN
    assert ports.store.conversations[ref().key].status is InboxStatus.OPEN
    assert inbox.notes and "failed" in inbox.notes[0][1].lower()
    assert "supervisor" in inbox.notes[0][1]
    assert "flaky_tool" in inbox.notes[0][1]
    assert inbox.notifications
    assert ports.notifier.notifications
    assert crm.notes["contact-1"]
    assert events_of(result, AuditEventType.HANDOFF)


async def test_build_agent_service_loads_business_content_and_policy() -> None:
    service = build_agent_service(Settings(business_config_dir="config"), make_ports())

    assert service.business.name == "Concesionaria del Sur"
    assert service.skills.get("handoff") is not None
    assert "erp_stock" in service.tools
    assert service.graph is not None


async def test_register_mcp_tools_adds_the_prefixed_name() -> None:
    service = build_agent_service(
        Settings(business_config_dir="config"),
        make_ports(),
        decider=ScriptedDecider(),
    )
    names_before = set(service.tools.names())

    async def run(**kwargs: Any) -> str:
        del kwargs
        return "ok"

    tool = StructuredTool.from_function(coroutine=run, name="search", description="docs")
    service.register_mcp_tools("docs", [tool])

    assert set(service.tools.names()) == names_before | {"docs__search"}


async def test_handoff_works_without_an_inbox_configured() -> None:
    ports = make_ports(inbox=None)
    service, _, _ = build_service(
        ports=ports,
        decisions=[Decision(action="handoff", reasoning="asked for a human")],
    )

    result = await service.handle_batch(ref(), [inbound("quiero hablar con alguien")])

    assert result.status is InboxStatus.OPEN
    assert ports.store.conversations[ref().key].status is InboxStatus.OPEN
    assert ports.notifier.notifications


async def test_responder_falls_back_to_the_business_text_when_the_model_is_empty() -> None:
    service, _, _ = build_service(
        decisions=[
            Decision(
                action="use_tool",
                reasoning="check stock",
                tool="erp_stock",
                tool_args={"product": "camioneta"},
            )
        ],
        replies=[""],
    )

    result = await service.handle_batch(ref(), [inbound("¿hay camionetas?")])

    assert result.reply is not None
    assert result.reply.text == BUSINESS.extra["fallback_reply"]


async def test_follow_up_job_uses_the_due_date_when_the_payload_has_no_schedule() -> None:
    ports = make_ports()
    service, _, _ = build_service(ports=ports)
    await ports.store.append_history(ref(), [inbound("sigo acá", at=NOW - timedelta(minutes=30))])
    job = follow_up_job(due=NOW - timedelta(hours=1), payload={"step_hours": 24})

    result = await service.handle_job(job)

    assert result.reply is None
    assert [event for event in result.events if event.data.get("reason") == "customer_replied"]


async def test_follow_up_with_a_naive_scheduled_at_assumes_utc() -> None:
    ports = make_ports()
    service, _, _ = build_service(ports=ports)
    await ports.store.append_history(
        ref(), [inbound("sigo interesado", at=NOW + timedelta(minutes=5))]
    )
    job = follow_up_job(payload={"step_hours": 24, "scheduled_at": "2026-01-15T12:00:00"})

    result = await service.handle_job(job)

    assert result.reply is None
    assert [event for event in result.events if event.data.get("reason") == "customer_replied"]


async def test_follow_up_with_a_naive_scheduled_at_before_the_reply_is_sent() -> None:
    ports = make_ports()
    service, _, _ = build_service(ports=ports)
    await ports.store.append_history(ref(), [inbound("hola", at=NOW + timedelta(minutes=5))])
    job = follow_up_job(payload={"step_hours": 24, "scheduled_at": "2026-01-15T12:10:00"})

    result = await service.handle_job(job)

    assert result.reply is not None


# --- the prompt folder ------------------------------------------------------


async def test_handoff_note_is_rendered_from_the_prompt_folder() -> None:
    crm = MemoryCRM()
    await crm.upsert_contact(contact(name="Ana"))
    inbox = MemoryInbox()
    ports = make_ports(crm=crm, inbox=inbox)
    service, _, _ = build_service(
        ports=ports,
        decisions=[Decision(action="handoff", reasoning="asked for a human", delegate="sales")],
    )

    await service.handle_batch(ref(), [inbound("quiero hablar con una persona")])

    note = inbox.notes[0][1]
    assert "Conversación derivada: Ana" in note
    assert "- Quiere: comprar una camioneta" in note
    assert "- Motivo: requested" in note


async def test_build_agent_service_loads_the_prompt_templates() -> None:
    service = build_agent_service(Settings(business_config_dir="config"), make_ports())

    assert service.prompts.names() == [
        "agendar",
        "calificar",
        "consultar-erp",
        "decidir",
        "responder",
        "resumir-handoff",
        "seguimiento",
        "sistema",
        "verificar",
    ]
