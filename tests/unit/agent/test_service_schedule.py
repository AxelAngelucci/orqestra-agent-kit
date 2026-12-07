"""``AgentService`` and the availability schedule: batch gate and scheduled jobs."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from tests.contract.support import MemoryInbox
from tests.unit.agent.support import (
    ScriptedDecider,
    StaticQualifications,
    follow_up_job,
    inbound,
    make_ports,
    qualification,
    ref,
)

from agent_kit.agent.permissions import PermissionPolicy
from agent_kit.agent.service import AgentService, build_agent_service
from agent_kit.config import Settings
from agent_kit.domain import AuditEventType, Decision, InboxStatus
from agent_kit.domain.business import BusinessProfile

POLICY = PermissionPolicy(auto=("crm_*", "erp_*", "calendar_*", "kb_search", "inbox_*"))

HOURS = {
    "lunes a viernes": "09:00 a 18:00",
    "sábados": "09:00-13:00",
    "domingos": "cerrado",
}

# 2026-01-15 is a Thursday.
TEAM_HOURS = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)
AGENT_HOURS = datetime(2026, 1, 15, 21, 30, tzinfo=UTC)
SUNDAY = datetime(2026, 1, 18, 12, 0, tzinfo=UTC)
NEXT_THURSDAY_CLOSE = datetime(2026, 1, 15, 18, 0, tzinfo=UTC)
NEXT_FRIDAY_OPENING = datetime(2026, 1, 16, 9, 0, tzinfo=UTC)
AWAY = "Ahora te atiende una persona del equipo."


def make_business(
    *,
    availability: str = "outside_business_hours",
    behavior: str = "handoff",
    away_message: str = AWAY,
) -> BusinessProfile:
    lines = [
        "---",
        "name: Concesionaria Demo",
        f"agent_availability: {availability}",
        f"team_hours_behavior: {behavior}",
        "timezone: UTC",
        "hours:",
    ]
    lines.extend(f'  "{day}": "{value}"' for day, value in HOURS.items())
    if away_message:
        lines.append(f'away_message: "{away_message}"')
    lines.extend(["---", "", "Somos una concesionaria de autos usados.", ""])
    return BusinessProfile.from_markdown("\n".join(lines))


def service_for(
    business: BusinessProfile,
    *,
    at: datetime,
    ports: Any = None,
    decisions: list[Decision] | None = None,
) -> tuple[AgentService, ScriptedDecider, Any]:
    ports = ports or make_ports()
    decider = ScriptedDecider(decisions=list(decisions or []))
    service = build_agent_service(
        Settings(),
        ports,
        decider=decider,
        qualifier=StaticQualifications(qualification()),
        business=business,
        policy=POLICY,
        clock=lambda: at,
    )
    return service, decider, ports


def skips(result: Any) -> list[Any]:
    return [event for event in result.events if event.data.get("skipped") and "what" in event.data]


async def test_always_availability_still_runs_the_graph() -> None:
    service, decider, _ = service_for(
        make_business(availability="always"),
        at=TEAM_HOURS,
        decisions=[Decision(action="respond", reasoning="answered", reply="Hola! ¿Qué buscás?")],
    )

    result = await service.handle_batch(ref(), [inbound("hola")])

    assert result.reply is not None
    assert result.reply.text == "Hola! ¿Qué buscás?"
    assert result.status is InboxStatus.PENDING
    assert decider.calls


async def test_message_during_team_hours_hands_off_with_the_away_message() -> None:
    inbox = MemoryInbox()
    service, decider, ports = service_for(
        make_business(), at=TEAM_HOURS, ports=make_ports(inbox=inbox)
    )

    result = await service.handle_batch(ref(), [inbound("hola, busco una camioneta")])

    assert result.reply is not None
    assert result.reply.text == AWAY
    assert result.status is InboxStatus.OPEN
    assert result.handoff is not None
    assert "horario-equipo" in result.handoff.labels
    assert decider.calls == []

    assert inbox.statuses[ref().key] is InboxStatus.OPEN
    assert "llegó en horario de atención" in inbox.notes[0][1]
    assert "horario-equipo" in inbox.labels[ref().key]
    assert inbox.notifications
    assert ports.notifier.notifications

    stored = await ports.store.get(ref())
    assert stored is not None
    assert stored.status is InboxStatus.OPEN
    assert [type(message).__name__ for message in stored.history] == [
        "InboundMessage",
        "OutboundMessage",
    ]
    assert stored.history[-1].text == AWAY

    assert [event.data["what"] for event in skips(result)] == ["team_hours"]
    assert [event for event in result.events if event.type is AuditEventType.HANDOFF]


async def test_message_outside_team_hours_is_answered_by_the_agent() -> None:
    service, _, _ = service_for(
        make_business(),
        at=AGENT_HOURS,
        decisions=[Decision(action="respond", reasoning="answered", reply="Sí, hay stock.")],
    )

    result = await service.handle_batch(ref(), [inbound("hola")])

    assert result.reply is not None
    assert result.reply.text == "Sí, hay stock."
    assert result.handoff is None
    assert result.status is InboxStatus.PENDING
    assert skips(result) == []


async def test_business_hours_mode_answers_inside_the_window() -> None:
    service, decider, _ = service_for(
        make_business(availability="business_hours"),
        at=TEAM_HOURS,
        decisions=[Decision(action="respond", reasoning="answered", reply="Estamos en horario.")],
    )

    result = await service.handle_batch(ref(), [inbound("hola")])

    assert result.reply is not None
    assert result.reply.text == "Estamos en horario."
    assert result.handoff is None
    assert decider.calls


async def test_business_hours_mode_hands_off_outside_the_window() -> None:
    service, decider, _ = service_for(make_business(availability="business_hours"), at=AGENT_HOURS)

    result = await service.handle_batch(ref(), [inbound("hola")])

    assert result.reply is not None
    assert result.reply.text == AWAY
    assert result.status is InboxStatus.OPEN
    assert decider.calls == []


async def test_handoff_without_an_away_message_sends_no_reply() -> None:
    service, _, ports = service_for(make_business(away_message=""), at=TEAM_HOURS)

    result = await service.handle_batch(ref(), [inbound("hola")])

    assert result.reply is None
    assert result.handoff is not None
    assert result.status is InboxStatus.OPEN
    stored = await ports.store.get(ref())
    assert stored is not None
    assert [type(message).__name__ for message in stored.history] == ["InboundMessage"]


async def test_silent_behavior_keeps_the_conversation_pending_without_replying() -> None:
    inbox = MemoryInbox()
    service, decider, ports = service_for(
        make_business(behavior="silent"), at=TEAM_HOURS, ports=make_ports(inbox=inbox)
    )

    result = await service.handle_batch(ref(), [inbound("hola, busco una camioneta")])

    assert result.reply is None
    assert result.handoff is None
    assert result.status is InboxStatus.PENDING
    assert decider.calls == []

    stored = await ports.store.get(ref())
    assert stored is not None
    assert stored.status is InboxStatus.PENDING
    assert [type(message).__name__ for message in stored.history] == ["InboundMessage"]

    assert inbox.statuses == {}
    assert inbox.notes == []
    assert inbox.notifications == []
    assert ports.notifier.notifications == []

    marked = [event for event in result.events if event.data.get("skipped") == "team_hours"]
    assert [event.type for event in marked] == [AuditEventType.MESSAGE]
    assert marked[0].data["count"] == 1
    assert marked[0].data["mode"] == "silent"
    assert [event.data["what"] for event in skips(result)] == ["team_hours"]


async def test_silent_behavior_also_applies_when_the_agent_window_is_over() -> None:
    service, _, _ = service_for(
        make_business(availability="business_hours", behavior="silent"), at=AGENT_HOURS
    )

    result = await service.handle_batch(ref(), [inbound("hola")])

    assert result.reply is None
    assert result.status is InboxStatus.PENDING
    assert [event.data["what"] for event in skips(result)] == ["team_hours"]
    assert [event.type for event in result.events if event.data.get("skipped") == "team_hours"] == [
        AuditEventType.MESSAGE
    ]


async def test_follow_up_due_during_team_hours_is_rescheduled_to_the_agent_window() -> None:
    ports = make_ports()
    service, _, _ = service_for(make_business(), at=TEAM_HOURS, ports=ports)
    job = follow_up_job(payload={"step_hours": 24, "scheduled_at": TEAM_HOURS.isoformat()})

    result = await service.handle_job(job)

    assert result.reply is None
    assert len(ports.scheduler.scheduled) == 1
    at, deferred = ports.scheduler.scheduled[0]
    assert at == NEXT_THURSDAY_CLOSE
    assert deferred.id == job.id
    assert deferred.due == NEXT_THURSDAY_CLOSE
    assert deferred.payload["step_hours"] == 24
    assert [event.data["what"] for event in skips(result)] == ["follow_up"]
    assert "rescheduled_for" in skips(result)[0].data


async def test_reminder_due_during_team_hours_is_not_sent() -> None:
    ports = make_ports()
    service, _, _ = service_for(make_business(), at=TEAM_HOURS, ports=ports)
    job = follow_up_job(kind="reminder", payload={"text": "Te esperamos mañana a las 10."})

    result = await service.handle_job(job)

    assert result.reply is None
    at, deferred = ports.scheduler.scheduled[0]
    assert at == NEXT_THURSDAY_CLOSE
    assert deferred.payload["text"] == "Te esperamos mañana a las 10."
    assert [event.data["what"] for event in skips(result)] == ["reminder"]


async def test_follow_up_due_in_the_agent_window_is_sent() -> None:
    ports = make_ports()
    service, _, _ = service_for(make_business(), at=AGENT_HOURS, ports=ports)
    job = follow_up_job(
        payload={"step_hours": 24, "scheduled_at": (AGENT_HOURS - timedelta(hours=25)).isoformat()}
    )

    result = await service.handle_job(job)

    assert result.reply is not None
    assert skips(result) == []
    assert [deferred.payload["step_hours"] for _, deferred in ports.scheduler.scheduled] == [72]


async def test_follow_up_due_on_a_closed_day_is_sent_under_outside_business_hours() -> None:
    ports = make_ports()
    service, _, _ = service_for(make_business(), at=SUNDAY, ports=ports)
    job = follow_up_job(
        payload={"step_hours": 24, "scheduled_at": (SUNDAY - timedelta(hours=25)).isoformat()}
    )

    result = await service.handle_job(job)

    assert result.reply is not None
    assert skips(result) == []


async def test_job_under_business_hours_mode_moves_to_the_next_opening() -> None:
    ports = make_ports()
    service, _, _ = service_for(
        make_business(availability="business_hours"), at=AGENT_HOURS, ports=ports
    )
    job = follow_up_job(kind="reminder", payload={"text": "Te esperamos mañana a las 10."})

    result = await service.handle_job(job)

    assert result.reply is None
    at, _ = ports.scheduler.scheduled[0]
    assert at == NEXT_FRIDAY_OPENING


@pytest.mark.parametrize("at", [TEAM_HOURS, AGENT_HOURS, SUNDAY])
async def test_the_clock_injected_into_the_service_decides(at: datetime) -> None:
    service, _, _ = service_for(
        make_business(),
        at=at,
        decisions=[Decision(action="respond", reasoning="answered", reply="Hola!")],
    )

    result = await service.handle_batch(ref(), [inbound("hola")])

    if at is TEAM_HOURS:
        assert result.reply is not None
        assert result.reply.text == AWAY
    else:
        assert result.reply is not None
        assert result.reply.text == "Hola!"
