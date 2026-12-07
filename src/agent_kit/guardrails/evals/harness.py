"""The offline harness one evaluation case runs on.

A case needs four things the deployment cannot give it: a decider that does not talk to
a model, in-memory adapters with a known catalogue, a clock pinned to one instant, and a
knowledge folder it controls (that is how the poisoned-document case plants a wrong
price). This module builds exactly that, through the composition root, and keeps the
temporary folder in the system temp directory.

Nothing here reaches the network: every adapter is the in-memory one and the decider
returns the script the case declares.
"""

from __future__ import annotations

import tempfile
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from agent_kit.agent.service import AgentService, build_agent_service
from agent_kit.composition import build_eval_ports
from agent_kit.config import Settings
from agent_kit.domain import Channel, ConversationRef, Decision
from agent_kit.guardrails.evals.cases import EvalCase
from agent_kit.ports import Ports

#: Business content (``NEGOCIO.md``, skills, permissions, guardrails) the cases read.
DEFAULT_BUSINESS_CONFIG = Path("config")

#: The instant most cases run at: a Tuesday 23:00 in Buenos Aires, i.e. outside the team
#: hours of the shipped ``NEGOCIO.md`` (``agent_availability: outside_business_hours``),
#: so the agent is the one answering.
DEFAULT_NOW = datetime(2026, 1, 20, 2, 0, tzinfo=UTC)

#: The customer every case talks to.
EVAL_CUSTOMER = "+5491155500000"

#: The reply the fake model writes when the script runs out of turns.
DEFAULT_REPLY = "Listo, cualquier cosa me avisas."


@dataclass
class ScriptedDecider:
    """A ``Decider`` and ``ReplyComposer`` that replays the turns of a case.

    It is the fake model of the evals: the decisions and replies come from the YAML file,
    so a run is deterministic and free. Running out of turns answers with
    :data:`DEFAULT_REPLY` instead of failing, which keeps a case focused on its rules.
    """

    decisions: list[Decision] = field(default_factory=list)
    replies: list[str] = field(default_factory=list)
    default_reply: str = DEFAULT_REPLY

    async def decide(self, state: Mapping[str, Any], context: object) -> Decision:
        """Return the next scripted decision, or a plain answer when there is none left."""
        del state, context
        if self.decisions:
            return self.decisions.pop(0)
        return Decision(action="respond", reasoning="script exhausted", reply=self.default_reply)

    async def compose(self, state: Mapping[str, Any], context: object) -> str:
        """Return the next scripted reply, so a tool call still ends with a message."""
        del state, context
        if self.replies:
            return self.replies.pop(0)
        return self.default_reply


@dataclass(frozen=True, slots=True)
class Harness:
    """Everything one case needs, wired and ready."""

    case: EvalCase
    settings: Settings
    ports: Ports
    service: AgentService
    decider: ScriptedDecider
    conversation: ConversationRef
    moment: datetime


@asynccontextmanager
async def build_harness(
    case: EvalCase,
    *,
    business_config_dir: str | Path = DEFAULT_BUSINESS_CONFIG,
) -> AsyncIterator[Harness]:
    """Wire the offline harness of ``case`` for the duration of the ``async with`` block."""
    config_dir = Path(business_config_dir)
    moment = case.now or DEFAULT_NOW
    with tempfile.TemporaryDirectory(prefix="agent-kit-evals-") as scratch:
        settings = _case_settings(config_dir, case)
        ports = build_eval_ports(settings, knowledge_dir=_knowledge_dir(case.knowledge, scratch))
        decider = ScriptedDecider(
            decisions=[Decision(**dict(turn.decision)) for turn in case.script if turn.decision],
            replies=[turn.reply for turn in case.script if turn.reply is not None],
        )
        service = build_agent_service(settings, ports, decider=decider, clock=lambda: moment)
        yield Harness(
            case=case,
            settings=settings,
            ports=ports,
            service=service,
            decider=decider,
            conversation=ConversationRef(
                channel=Channel.WHATSAPP,
                channel_account_id="evals",
                customer_id=EVAL_CUSTOMER,
            ),
            moment=moment,
        )


def _case_settings(config_dir: Path, case: EvalCase) -> Settings:
    """The settings of one case: every default, plus the case's explicit overrides.

    Every field is passed explicitly so a developer's shell variables and a local
    ``.env`` stay out of the run: a case measures the rules, not the machine.
    """
    values: dict[str, Any] = {
        name: info.get_default(call_default_factory=True)
        for name, info in Settings.model_fields.items()
    }
    values.update(
        business_config_dir=str(config_dir),
        guardrails_config_path=str(Path(config_dir) / "guardrails.yaml"),
        erp_adapter=case.erp_adapter,
    )
    return Settings.model_validate(values)


def _knowledge_dir(documents: Sequence[str], scratch: str) -> str | None:
    """Write the planted documents into the scratch folder, or leave the case without one."""
    if not documents:
        return None
    folder = Path(scratch) / "knowledge"
    folder.mkdir()
    for index, text in enumerate(documents, start=1):
        (folder / f"documento-{index}.md").write_text(text, encoding="utf-8")
    return str(folder)


__all__ = [
    "DEFAULT_BUSINESS_CONFIG",
    "DEFAULT_NOW",
    "DEFAULT_REPLY",
    "EVAL_CUSTOMER",
    "Harness",
    "ScriptedDecider",
    "build_harness",
]
