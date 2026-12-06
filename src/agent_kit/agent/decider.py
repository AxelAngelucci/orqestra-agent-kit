"""The ``decidir`` node brain: a structured decision plus the prompt behind it.

Two implementations exist: :class:`LLMDecider` for deployments and scripted deciders
in tests. Both satisfy :class:`Decider`; a decider that also satisfies
:class:`ReplyComposer` writes the final reply after a tool call.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from langchain.chat_models import init_chat_model
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from pydantic import BaseModel

from agent_kit.agent.skills import Skill
from agent_kit.agent.state import Estado
from agent_kit.config import Settings
from agent_kit.domain import (
    BusinessProfile,
    Contact,
    Decision,
    InboundMessage,
    LeadQualification,
    Message,
    OutboundMessage,
)

_SYSTEM_HEADER = """You are the assistant of the business described below. You answer the
customer, using only the facts in the business file and in the tool results.

Rules:
- Answer in the customer's language, following the business tone exactly.
- Never promise anything the business file does not authorise; hand off instead.
- Use one tool per turn and only when it is needed to answer with real data.
- Reply with the structured schema: `action` is `use_tool`, `respond` or `handoff`.
- `use_tool` requires `tool` (one of the tools listed) and `tool_args`.
- `respond` requires `reply`, written as the message the customer will read.
- `handoff` sets `delegate` and explains in `reasoning` why a human must take over.
"""


@dataclass(frozen=True, slots=True)
class DecisionContext:
    """Everything the decider knows besides the transcript."""

    business: BusinessProfile
    skills: Sequence[Skill] = ()
    contact: Contact | None = None
    qualification: LeadQualification | None = None
    tools: Mapping[str, str] = field(default_factory=dict)


@runtime_checkable
class Decider(Protocol):
    """Decides the next step of the loop."""

    async def decide(self, state: Estado, context: DecisionContext) -> Decision:
        """Return the next action for this conversation."""
        ...


@runtime_checkable
class ReplyComposer(Protocol):
    """Writes the final reply after a tool call or a resumed approval."""

    async def compose(self, state: Estado, context: DecisionContext) -> str:
        """Return the message the customer should read."""
        ...


def render_transcript(messages: Sequence[Message], *, limit: int = 20) -> str:
    """Render the last ``limit`` messages as ``inbound``/``outbound`` lines."""
    lines: list[str] = []
    for message in messages[-limit:]:
        if isinstance(message, InboundMessage):
            lines.append(f"customer: {message.text}")
        elif isinstance(message, OutboundMessage):
            lines.append(f"agent: {message.text}")
    return "\n".join(lines)


def _text_of(message: BaseMessage) -> str:
    content = message.content
    if isinstance(content, str):
        return content.strip()
    parts: list[str] = []
    for block in content:
        if isinstance(block, str):
            parts.append(block)
        elif isinstance(block, Mapping) and isinstance(block.get("text"), str):
            parts.append(str(block["text"]))
    return "\n".join(parts).strip()


def _to_decision(payload: Any) -> Decision:
    if isinstance(payload, Decision):
        return payload
    if isinstance(payload, BaseModel):
        data: dict[str, Any] = payload.model_dump()
    elif isinstance(payload, Mapping):
        data = dict(payload)
    else:
        raise TypeError(f"structured output is not a decision: {type(payload).__name__}")
    return Decision(
        action=data["action"],
        reasoning=str(data.get("reasoning") or ""),
        tool=data.get("tool"),
        tool_args=data.get("tool_args"),
        reply=data.get("reply"),
        delegate=data.get("delegate"),
    )


class LLMDecider:
    """Decides with a chat model constrained to the :class:`Decision` schema."""

    def __init__(self, settings: Settings, *, model: BaseChatModel | None = None) -> None:
        self._settings = settings
        self._model = model

    # --- prompt -----------------------------------------------------------

    def build_prompt(self, state: Estado, context: DecisionContext) -> list[BaseMessage]:
        """Assemble the system prompt plus the transcript as chat messages."""
        return [SystemMessage(content=self._system_prompt(context)), *self._transcript(state)]

    def build_reply_prompt(self, state: Estado, context: DecisionContext) -> list[BaseMessage]:
        """Assemble the prompt that writes the final reply after a tool call."""
        parts = [self._system_prompt(context), "Write only the reply for the customer."]
        tool_call = state.get("tool_call")
        if tool_call is not None and tool_call.result is not None:
            parts.append(f"Tool result of `{tool_call.tool}`: {tool_call.result}")
        verification = state.get("verification")
        if verification is not None and verification.get("status") == "reintentar":
            parts.append(f"The tool did not produce a usable answer: {verification.get('reason')}")
        return [
            SystemMessage(content="\n\n".join(parts)),
            *self._transcript(state),
            HumanMessage(content="Write the reply now, following the business tone."),
        ]

    def _system_prompt(self, context: DecisionContext) -> str:
        sections = [
            _SYSTEM_HEADER,
            "# Business file (config/NEGOCIO.md)",
            context.business.raw_markdown,
        ]
        if context.business.tone:
            sections.append(f"# Tone\n{context.business.tone}")
        if context.skills:
            sections.append(
                "# Procedures for this conversation\n"
                + "\n\n".join(skill.prompt_block for skill in context.skills)
            )
        if context.tools:
            catalogue = "\n".join(
                f"- {name}: {text}" for name, text in sorted(context.tools.items())
            )
            sections.append(f"# Tools\n{catalogue}")
        qualification = context.qualification
        if qualification is not None:
            criteria = qualification.criteria
            sections.append(
                "# Lead so far\n"
                f"score: {qualification.score} ({qualification.temperature.value}); "
                f"stage: {qualification.suggested_stage}; "
                f"need: {criteria.need or 'unknown'}; "
                f"budget: {criteria.budget or 'unknown'}; "
                f"urgency: {criteria.urgency or 'unknown'}; "
                f"decision maker: {criteria.decision_maker or 'unknown'}"
            )
        if context.contact is not None:
            sections.append(
                "# Customer\n"
                f"name: {context.contact.name}; stage: {context.contact.stage}; "
                f"labels: {', '.join(context.contact.labels) or 'none'}"
            )
        return "\n\n".join(section for section in sections if section.strip())

    @staticmethod
    def _transcript(state: Estado) -> list[BaseMessage]:
        messages: list[BaseMessage] = []
        for message in state.get("messages") or []:
            if isinstance(message, InboundMessage):
                messages.append(HumanMessage(content=message.text))
            elif isinstance(message, OutboundMessage):
                messages.append(AIMessage(content=message.text))
        return messages

    # --- calls ------------------------------------------------------------

    def chat_model(self) -> BaseChatModel:
        if self._model is None:
            if not self._settings.llm_configured:
                raise RuntimeError("the LLM is not configured (set LLM_API_KEY or LLM_BASE_URL)")
            kwargs: dict[str, Any] = {"model_provider": self._settings.llm_provider}
            if self._settings.llm_api_key is not None:
                kwargs["api_key"] = self._settings.llm_api_key.get_secret_value()
            if self._settings.llm_base_url:
                kwargs["base_url"] = self._settings.llm_base_url
            self._model = init_chat_model(self._settings.llm_model, **kwargs)
        return self._model

    async def decide(self, state: Estado, context: DecisionContext) -> Decision:
        """Ask the model for a structured decision, degrading to a handoff."""
        try:
            model = self.chat_model()
            structured = model.with_structured_output(Decision)
            payload = await structured.ainvoke(self.build_prompt(state, context))
        except Exception as exc:
            return _handoff(f"LLM unavailable: {exc}")
        try:
            return _to_decision(payload)
        except (KeyError, TypeError, ValueError) as exc:
            return _handoff(f"invalid decision from the model: {exc}")

    async def compose(self, state: Estado, context: DecisionContext) -> str:
        """Write the reply for the customer, degrading to the business fallback text."""
        fallback = str(context.business.extra.get("fallback_reply") or "")
        try:
            model = self.chat_model()
            answer = await model.ainvoke(self.build_reply_prompt(state, context))
        except Exception:
            return fallback
        return _text_of(answer) or fallback


def _handoff(reason: str) -> Decision:
    return Decision(action="handoff", reasoning=reason, delegate="human")


def fallback_reply(business: BusinessProfile) -> str:
    """The business-configured reply used when the model cannot write one."""
    return str(business.extra.get("fallback_reply") or "")


__all__ = [
    "Decider",
    "DecisionContext",
    "LLMDecider",
    "ReplyComposer",
    "fallback_reply",
    "render_transcript",
]
