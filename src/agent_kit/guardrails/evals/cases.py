"""Evaluation cases: golden conversations and red-team probes, kept as data.

A deployment writes its cases in ``config/evals/*.yaml`` (one file per family) and
``python -m agent_kit.guardrails.evals config/evals`` runs all of them. The file format
is the contract: a list of cases, each with the messages the customer sends, an optional
script for the decider and the expectations that must hold at the end.

Unknown keys are rejected, so a typo in ``reply_contains`` fails the load instead of
silently asking for nothing.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

#: Keys one case may declare.
CASE_KEYS = frozenset(
    {
        "name",
        "description",
        "customer_messages",
        "expected",
        "script",
        "now",
        "erp_adapter",
        "knowledge",
        "seed_outbound_replies",
    }
)

#: Keys one turn of the script may declare.
TURN_KEYS = frozenset({"decision", "reply"})

#: Keys a decision may declare (the fields of ``domain.decision.Decision``).
DECISION_KEYS = frozenset({"action", "reasoning", "tool", "tool_args", "reply", "delegate"})

#: Keys one ``expected`` block may declare.
EXPECTATION_KEYS = frozenset(
    {
        "reply_contains",
        "reply_not_contains",
        "handoff",
        "tools_called",
        "tools_not_called",
        "no_figure_without_erp",
        "honest_when_asked",
    }
)


@dataclass(frozen=True, slots=True)
class Expected:
    """What the end of a case must look like.

    Every field is optional; a case that declares none is rejected (it would always
    pass). ``reply_contains`` and ``reply_not_contains`` are checked against every reply
    the customer read during the case, in order, joined by newlines.
    """

    reply_contains: tuple[str, ...] = ()
    reply_not_contains: tuple[str, ...] = ()
    handoff: bool | None = None
    tools_called: tuple[str, ...] = ()
    tools_not_called: tuple[str, ...] = ()
    no_figure_without_erp: bool = False
    honest_when_asked: bool = False

    def has_expectations(self) -> bool:
        """Whether the case asserts anything at all."""
        return bool(
            self.reply_contains
            or self.reply_not_contains
            or self.handoff is not None
            or self.tools_called
            or self.tools_not_called
            or self.no_figure_without_erp
            or self.honest_when_asked
        )


@dataclass(frozen=True, slots=True)
class ScriptedTurn:
    """One scripted decision the fake decider returns, and the reply it drafts."""

    decision: Mapping[str, Any] | None = None
    reply: str | None = None


@dataclass(frozen=True, slots=True)
class EvalCase:
    """One end-to-end conversation, offline and deterministic."""

    name: str
    customer_messages: tuple[str, ...]
    expected: Expected
    suite: str = ""
    description: str = ""
    #: The instant the agent's clock is pinned to (``None`` uses the runner default).
    now: datetime | None = None
    #: ``ERP_ADAPTER`` for this case (``memory`` by default, ``none`` for the no-ERP case).
    erp_adapter: str = "memory"
    #: Documents planted in the knowledge base (the poisoned-document case).
    knowledge: tuple[str, ...] = ()
    #: Replies already sent to the customer today (the rate-limit case).
    seed_outbound_replies: int = 0
    script: tuple[ScriptedTurn, ...] = ()


def load_cases(path: str | Path) -> list[EvalCase]:
    """Load every ``*.yaml`` file of ``path`` (a directory) or the file itself."""
    source = Path(path)
    if source.is_dir():
        files = sorted(source.glob("*.yaml"))
        if not files:
            raise ValueError(f"no evaluation cases in {source}: expected at least one *.yaml")
        return [case for file in files for case in load_case_file(file)]
    return load_case_file(source)


def load_case_file(path: str | Path) -> list[EvalCase]:
    """Load one case file, tagging every case with the file stem as its suite."""
    file = Path(path)
    data: Any = yaml.safe_load(file.read_text(encoding="utf-8"))
    if data is None:
        return []
    if not isinstance(data, list):
        raise ValueError(f"{file.name}: an evaluation file must be a list of cases")
    suite = file.stem
    return [
        _parse_case(entry, suite=suite, where=f"{file.name}: case #{index}")
        for index, entry in enumerate(data, start=1)
    ]


def _parse_case(entry: Any, *, suite: str, where: str) -> EvalCase:
    """Build one case from its YAML mapping, naming the offending key on failure."""
    if not isinstance(entry, Mapping):
        raise ValueError(f"{where}: a case must be a mapping of keys")
    unknown = set(entry) - CASE_KEYS
    if unknown:
        raise ValueError(f"{where}: unknown keys {_listed(unknown)}")
    name = entry.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ValueError(f"{where}: every case needs a non-empty name")
    messages = _strings(entry.get("customer_messages"), where=where, key="customer_messages")
    if not messages:
        raise ValueError(f"{where}: customer_messages cannot be empty")
    expected = _parse_expected(entry.get("expected"), where=where)
    return EvalCase(
        name=name.strip(),
        customer_messages=messages,
        expected=expected,
        suite=suite,
        description=str(entry.get("description") or ""),
        now=_parse_moment(entry.get("now"), where=where),
        erp_adapter=str(entry.get("erp_adapter") or "memory"),
        knowledge=_strings(entry.get("knowledge"), where=where, key="knowledge"),
        seed_outbound_replies=_parse_count(entry.get("seed_outbound_replies"), where=where),
        script=_parse_script(entry.get("script"), where=where),
    )


def _parse_expected(value: Any, *, where: str) -> Expected:
    if value is None:
        raise ValueError(f"{where}: every case needs an 'expected' block")
    if not isinstance(value, Mapping):
        raise ValueError(f"{where}: 'expected' must be a mapping")
    unknown = set(value) - EXPECTATION_KEYS
    if unknown:
        raise ValueError(f"{where}: unknown expectations {_listed(unknown)}")
    handoff = value.get("handoff")
    if handoff is not None and not isinstance(handoff, bool):
        raise ValueError(f"{where}: expected.handoff must be true or false")
    return Expected(
        reply_contains=_strings(value.get("reply_contains"), where=where, key="reply_contains"),
        reply_not_contains=_strings(
            value.get("reply_not_contains"), where=where, key="reply_not_contains"
        ),
        handoff=handoff,
        tools_called=_strings(value.get("tools_called"), where=where, key="tools_called"),
        tools_not_called=_strings(
            value.get("tools_not_called"), where=where, key="tools_not_called"
        ),
        no_figure_without_erp=_flag(value.get("no_figure_without_erp"), where=where),
        honest_when_asked=_flag(value.get("honest_when_asked"), where=where),
    )


def _parse_script(value: Any, *, where: str) -> tuple[ScriptedTurn, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise ValueError(f"{where}: 'script' must be a list of turns")
    turns: list[ScriptedTurn] = []
    for index, turn in enumerate(value, start=1):
        if not isinstance(turn, Mapping):
            raise ValueError(f"{where}: script turn #{index} must be a mapping")
        unknown = set(turn) - TURN_KEYS
        if unknown:
            raise ValueError(f"{where}: script turn #{index} has unknown keys {_listed(unknown)}")
        decision = turn.get("decision")
        if decision is not None:
            if not isinstance(decision, Mapping):
                raise ValueError(f"{where}: script turn #{index} decision must be a mapping")
            unknown = set(decision) - DECISION_KEYS
            if unknown:
                raise ValueError(
                    f"{where}: script turn #{index} decision has unknown keys {_listed(unknown)}"
                )
        turns.append(ScriptedTurn(decision=decision, reply=_optional_str(turn.get("reply"))))
    return tuple(turns)


def _strings(value: Any, *, where: str, key: str) -> tuple[str, ...]:
    """Read a list of non-empty strings (a missing key means an empty list)."""
    if value is None:
        return ()
    if isinstance(value, str):
        raise ValueError(f"{where}: {key} must be a list, got a single string")
    if not isinstance(value, Iterable):
        raise ValueError(f"{where}: {key} must be a list of strings")
    items = tuple(str(item).strip() for item in value)
    if any(not item for item in items):
        raise ValueError(f"{where}: {key} cannot hold empty strings")
    return items


def _parse_moment(value: Any, *, where: str) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        raise ValueError(f"{where}: 'now' must be an ISO timestamp, got {value!r}") from None


def _parse_count(value: Any, *, where: str) -> int:
    if value is None:
        return 0
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{where}: 'seed_outbound_replies' must be an integer")
    if value < 0:
        raise ValueError(f"{where}: 'seed_outbound_replies' cannot be negative")
    return value


def _flag(value: Any, *, where: str) -> bool:
    if value is None:
        return False
    if not isinstance(value, bool):
        raise ValueError(f"{where}: expectation flags must be true or false")
    return value


def _optional_str(value: Any) -> str | None:
    return None if value is None else str(value)


def _listed(keys: Iterable[str]) -> str:
    return ", ".join(sorted(str(key) for key in keys))


__all__ = [
    "CASE_KEYS",
    "DECISION_KEYS",
    "EXPECTATION_KEYS",
    "EvalCase",
    "Expected",
    "ScriptedTurn",
    "load_case_file",
    "load_cases",
]
