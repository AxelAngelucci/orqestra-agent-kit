"""The weekly handoff review: what the audit log says about the human side.

``python -m agent_kit.guardrails.evals.review --days 7`` reads the audit log of the last
seven days and prints one text report:

* how many conversations went to a person, grouped by why (abuse, off topic, rate limit,
  approval, requested, availability, injection, missing ERP);
* the customers that needed a person most often;
* five KPIs the video asks for, all derived from the log: first response time,
  unanswered messages that arrived while the agent was off, leads that ended waiting for
  a follow-up, appointments kept, and a conversion proxy (conversations that reached the
  quote/closed stage).

Everything is a proxy computed from what the agent recorded; nothing here calls a port
other than reading the audit sink.
"""

from __future__ import annotations

import asyncio
import inspect
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from agent_kit.domain import AuditEvent, AuditEventType, ToolStatus

#: Days of history a report covers when the caller does not ask for another window.
DEFAULT_DAYS = 7

#: Account ids of the synthetic conversations: neither is a handoff of a customer.
OUT_OF_BAND_ACCOUNTS: frozenset[str] = frozenset({"notifier", "worker"})

#: Handoff reasons of ``AgentService`` mapped onto the eight labels of the report.
REASON_GROUPS: Mapping[str, str] = {
    "abuse": "abuse",
    "off_topic": "off_topic",
    "rate_limit": "rate_limit",
    "prompt_injection": "injection",
    "erp_unavailable": "erp_availability",
    "horario-equipo": "availability",
    "horario del equipo": "availability",
    "team_window": "availability",
    "requested": "requested",
}

#: Reasons that belong to the approval family (``approval_rejected``, ``approval_failed``).
APPROVAL_PREFIX = "approval"

#: Tools whose success means the customer reached the quote/closed stage.
CONVERSION_TOOLS: frozenset[str] = frozenset({"erp_create_quote", "erp_create_order"})

#: CRM stages that count as "closed/quote" for the conversion proxy.
CONVERSION_STAGES: frozenset[str] = frozenset({"quote", "closed", "won", "ganado", "cerrado"})

#: How many customers the report lists.
TOP_CUSTOMERS = 5

#: Command line of the module (printed by ``--help`` and on a usage error).
USAGE = "usage: python -m agent_kit.guardrails.evals.review [--days N] [--config DIR]"


@dataclass(frozen=True, slots=True)
class HandoffReview:
    """One report: the handoffs, the customers and the five KPIs of the window."""

    days: int
    since: datetime
    handoffs: Mapping[str, int] = field(default_factory=dict)
    top_customers: tuple[tuple[str, int], ...] = ()
    first_response_average_seconds: float | None = None
    first_response_conversations: int = 0
    unanswered_outside_hours: int = 0
    leads_without_follow_up: int = 0
    appointments_reserved: int = 0
    appointments_cancelled: int = 0
    conversions: int = 0

    @property
    def total_handoffs(self) -> int:
        """How many conversations went to a person inside the window."""
        return sum(self.handoffs.values())

    @property
    def kept_appointments(self) -> int:
        """Reservations that were not cancelled afterwards."""
        return max(self.appointments_reserved - self.appointments_cancelled, 0)

    def render(self) -> str:
        """The text report the CLI prints and the team keeps."""
        lines = [
            f"Handoff review — last {self.days} days (since {self.since.isoformat()})",
            "",
            f"Handoffs: {self.total_handoffs}",
        ]
        if self.handoffs:
            width = max(len(reason) for reason in self.handoffs)
            lines.extend(
                f"  {reason.ljust(width)}  {count}"
                for reason, count in sorted(
                    self.handoffs.items(), key=lambda item: (-item[1], item[0])
                )
            )
        else:
            lines.append("  (no handoff in the window)")
        lines.extend(["", f"Top customers (up to {TOP_CUSTOMERS}):"])
        if self.top_customers:
            width = max(len(customer) for customer, _ in self.top_customers)
            lines.extend(
                f"  {customer.ljust(width)}  {count}" for customer, count in self.top_customers
            )
        else:
            lines.append("  (nobody needed a person)")
        lines.extend(
            [
                "",
                "Video KPIs:",
                f"  first response: {self._first_response()}",
                f"  unanswered outside hours: {self.unanswered_outside_hours}",
                f"  leads waiting for a follow-up: {self.leads_without_follow_up}",
                "  appointments kept: "
                f"{self.kept_appointments} of {self.appointments_reserved} reserved",
                f"  conversion proxy (quote/closed stage): {self.conversions} conversations",
            ]
        )
        return "\n".join(lines)

    def _first_response(self) -> str:
        if self.first_response_average_seconds is None:
            return "no answered conversation in the window"
        return (
            f"{self.first_response_average_seconds:.1f} s on average "
            f"over {self.first_response_conversations} conversations"
        )


async def review(
    audit: object,
    *,
    days: int = DEFAULT_DAYS,
    now: datetime | None = None,
) -> HandoffReview:
    """Read the audit sink and summarize the last ``days`` days."""
    moment = now or datetime.now(UTC)
    since = moment - timedelta(days=days)
    return summarize(await read_events(audit, since), days=days, now=moment)


async def read_events(audit: object, since: datetime) -> list[AuditEvent]:
    """Read the events since ``since`` through the optional capability of the sink.

    A sink that cannot be read (or that has no ``read_since``) contributes no events, so
    the report says "nothing happened" instead of failing.
    """
    reader: Callable[..., object] | None = getattr(audit, "read_since", None)
    if callable(reader):
        result: Any = reader(since)
        if inspect.isawaitable(result):
            result = await result
        return [event for event in result if isinstance(event, AuditEvent)]
    events = getattr(audit, "events", None)
    if isinstance(events, list):
        return [event for event in events if isinstance(event, AuditEvent) and event.at >= since]
    return []


def summarize(
    events: Iterable[AuditEvent],
    *,
    days: int = DEFAULT_DAYS,
    now: datetime | None = None,
) -> HandoffReview:
    """Compute the report from one batch of audit events (pure, no I/O)."""
    moment = now or datetime.now(UTC)
    since = moment - timedelta(days=days)
    window = [
        event
        for event in events
        if event.at >= since and event.conversation.channel_account_id not in OUT_OF_BAND_ACCOUNTS
    ]
    handoffs: dict[str, int] = {}
    by_customer: dict[str, int] = {}
    for event in window:
        if event.type is not AuditEventType.HANDOFF:
            continue
        reason = canonical_reason(event)
        handoffs[reason] = handoffs.get(reason, 0) + 1
        customer = event.conversation.customer_id
        by_customer[customer] = by_customer.get(customer, 0) + 1
    top = sorted(by_customer.items(), key=lambda item: (-item[1], item[0]))[:TOP_CUSTOMERS]

    conversations = _by_conversation(window)
    responses = [
        seconds
        for seconds in (_first_response(events) for events in conversations.values())
        if seconds is not None
    ]
    return HandoffReview(
        days=days,
        since=since,
        handoffs=handoffs,
        top_customers=tuple(top),
        first_response_average_seconds=(sum(responses) / len(responses)) if responses else None,
        first_response_conversations=len(responses),
        unanswered_outside_hours=sum(
            _unanswered_outside_hours(events) for events in conversations.values()
        ),
        leads_without_follow_up=sum(
            _awaiting_follow_up(events) for events in conversations.values()
        ),
        appointments_reserved=_appointments_reserved(window),
        appointments_cancelled=_appointments_cancelled(window),
        conversions=len(_converted_conversations(window)),
    )


def canonical_reason(event: AuditEvent) -> str:
    """The report label of one handoff event (``labels[1]``), grouped when it is a family."""
    labels = event.data.get("labels")
    reason = ""
    if isinstance(labels, list) and len(labels) > 1:
        reason = str(labels[1])
    reason = reason or str(event.data.get("reason") or "unknown")
    if reason.startswith(APPROVAL_PREFIX):
        return "approval"
    return REASON_GROUPS.get(reason, reason)


def _by_conversation(events: Sequence[AuditEvent]) -> dict[str, list[AuditEvent]]:
    """Group the events per conversation, oldest first."""
    grouped: dict[str, list[AuditEvent]] = {}
    for event in events:
        grouped.setdefault(event.conversation.key, []).append(event)
    for items in grouped.values():
        items.sort(key=lambda event: (event.at, event.id))
    return grouped


def _is_message(event: AuditEvent, direction: str) -> bool:
    """Whether the event is a delivered message in ``direction`` (skips are not messages)."""
    return (
        event.type is AuditEventType.MESSAGE
        and event.data.get("direction") == direction
        and not event.data.get("skipped")
    )


def _first_response(events: Sequence[AuditEvent]) -> float | None:
    """Seconds between the first message of the customer and the first answer after it."""
    asked: datetime | None = None
    for event in events:
        if asked is None and _is_message(event, "in"):
            asked = event.at
            continue
        if asked is not None and _is_message(event, "out") and event.at >= asked:
            return (event.at - asked).total_seconds()
    return None


def _unanswered_outside_hours(events: Sequence[AuditEvent]) -> int:
    """Messages the agent did not answer while the team had it (the availability rule)."""
    team_hours = [
        event.at
        for event in events
        if event.type is AuditEventType.DECISION and event.data.get("what") == "team_hours"
    ]
    if not team_hours:
        return 0
    unanswered = 0
    for index, event in enumerate(events):
        if not _is_message(event, "in"):
            continue
        answered = any(
            _is_message(later, "out") and later.at >= event.at for later in events[index + 1 :]
        )
        handed_here = any(moment >= event.at for moment in team_hours)
        if not answered and handed_here:
            unanswered += 1
    return unanswered


def _awaiting_follow_up(events: Sequence[AuditEvent]) -> int:
    """Whether the conversation ended with the customer waiting and nobody took it."""
    messages = [event for event in events if _is_message(event, "in") or _is_message(event, "out")]
    if not messages or not _is_message(messages[-1], "in"):
        return 0
    handoffs = [event for event in events if event.type is AuditEventType.HANDOFF]
    return 0 if handoffs else 1


def _tool_events(events: Sequence[AuditEvent], tool: str) -> list[AuditEvent]:
    """The successful calls of one tool."""
    return [
        event
        for event in events
        if event.type is AuditEventType.TOOL_CALL
        and event.data.get("tool") == tool
        and event.data.get("status") == ToolStatus.OK.value
    ]


def _booking_id(event: AuditEvent, key: str) -> str | None:
    """The booking id a ``calendar_*`` call carries, in its result or in its arguments."""
    result = event.data.get("result")
    if isinstance(result, dict) and result.get(key):
        return str(result[key])
    args = event.data.get("args")
    if isinstance(args, dict) and args.get(key):
        return str(args[key])
    return None


def _appointments_reserved(events: Sequence[AuditEvent]) -> int:
    """Appointments the calendar accepted (one per booking id)."""
    ids = {
        booking
        for event in _tool_events(events, "calendar_reserve")
        for booking in [_booking_id(event, "booking_id")]
        if booking
    }
    return len(ids)


def _appointments_cancelled(events: Sequence[AuditEvent]) -> int:
    """Appointments the customer cancelled (one per booking id)."""
    ids = {
        booking
        for event in _tool_events(events, "calendar_cancel")
        for booking in [_booking_id(event, "booking_id")]
        if booking
    }
    return len(ids)


def _converted_conversations(events: Sequence[AuditEvent]) -> set[str]:
    """Conversations that reached the quote/closed stage, by tool call or CRM stage."""
    converted: set[str] = set()
    for event in events:
        if event.type is not AuditEventType.TOOL_CALL:
            continue
        if event.data.get("status") != ToolStatus.OK.value:
            continue
        tool = str(event.data.get("tool") or "")
        if tool in CONVERSION_TOOLS:
            converted.add(event.conversation.key)
            continue
        if tool == "crm_set_stage":
            args = event.data.get("args")
            stage = str(args.get("stage") if isinstance(args, dict) else "").lower()
            if stage in CONVERSION_STAGES:
                converted.add(event.conversation.key)
    return converted


def main(argv: Sequence[str] | None = None) -> int:
    """Print the review of the last ``--days`` days; the process exit code is the result."""
    arguments = list(sys.argv[1:] if argv is None else argv)
    days, config_dir = _parse(arguments)
    if days is None:
        return 2
    # Imported here so the CLI stays a thin shell and the module imports nothing heavy.
    from agent_kit.composition import build_audit_log
    from agent_kit.config import Settings

    settings = Settings(business_config_dir=config_dir)
    report = asyncio.run(review(build_audit_log(settings), days=days))
    print(report.render())
    return 0


def _parse(arguments: Sequence[str]) -> tuple[int | None, str]:
    """Read ``--days N`` and ``--config DIR`` from the command line."""
    days = DEFAULT_DAYS
    config_dir = "config"
    index = 0
    while index < len(arguments):
        argument = arguments[index]
        if argument in ("-h", "--help"):
            print(USAGE)
            return None, config_dir
        if argument == "--days" and index + 1 < len(arguments):
            try:
                days = int(arguments[index + 1])
            except ValueError:
                print(
                    f"error: --days needs a number, got {arguments[index + 1]!r}", file=sys.stderr
                )
                return None, config_dir
            index += 2
            continue
        if argument == "--config" and index + 1 < len(arguments):
            config_dir = arguments[index + 1]
            index += 2
            continue
        print(f"error: unknown argument {argument!r}", file=sys.stderr)
        print(USAGE, file=sys.stderr)
        return None, config_dir
    if days <= 0:
        print("error: --days must be positive", file=sys.stderr)
        return None, config_dir
    return days, config_dir


if __name__ == "__main__":
    raise SystemExit(main())
