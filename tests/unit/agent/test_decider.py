"""The decider: prompt assembly and the structured-output LLM implementation."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, BaseMessage
from tests.unit.agent.support import (
    BUSINESS,
    ScriptedDecider,
    StructuredFakeChatModel,
    qualification,
    ref,
)

from agent_kit.agent.decider import DecisionContext, LLMDecider, ReplyComposer
from agent_kit.agent.prompts import PromptLibrary
from agent_kit.agent.skills import SkillLibrary
from agent_kit.config import Settings
from agent_kit.domain import BusinessProfile, Contact, Decision, InboundMessage, OutboundMessage

SKILLS = SkillLibrary.from_directory("config/skills")

PERSONA_DOC = """---
name: Concesionaria Demo
agent_name: Martín
agent_role: del equipo de atención de la concesionaria
---

Somos una concesionaria de autos usados.
"""


def state_with(messages: list[Any]) -> dict[str, Any]:
    return {
        "conversation": ref(),
        "messages": messages,
        "iteration": 0,
        "qualification": qualification(),
    }


def context() -> DecisionContext:
    return DecisionContext(
        business=BUSINESS,
        skills=SKILLS.select("quiero cotizar una camioneta"),
        contact=Contact(name="Ana", id="contact-1", phone="+5491100000000", stage="qualifying"),
        qualification=qualification(),
        tools={"erp_stock": "Check stock availability of a product. Args: product: str"},
    )


def test_prompt_carries_the_business_file_verbatim() -> None:
    decider = LLMDecider(Settings(), model=StructuredFakeChatModel(responses=[]))

    prompt = decider.build_prompt(state_with([]), context())

    system = prompt[0]
    assert isinstance(system, BaseMessage)
    assert system.type == "system"
    assert BUSINESS.raw_markdown in str(system.content)
    assert BUSINESS.name in str(system.content)


def test_prompt_injects_the_selected_skills_only() -> None:
    decider = LLMDecider(Settings(), model=StructuredFakeChatModel(responses=[]))
    decision_context = context()

    prompt = decider.build_prompt(state_with([]), decision_context)
    system = str(prompt[0].content)

    for skill in decision_context.skills:
        assert skill.body.strip() in system
    assert SKILLS.get("handoff").body.strip() not in system


def test_prompt_lists_the_available_tools() -> None:
    decider = LLMDecider(Settings(), model=StructuredFakeChatModel(responses=[]))

    prompt = decider.build_prompt(state_with([]), context())

    assert "erp_stock" in str(prompt[0].content)


def test_prompt_includes_the_transcript_turns() -> None:
    decider = LLMDecider(Settings(), model=StructuredFakeChatModel(responses=[]))
    messages = [
        InboundMessage(
            id="m1",
            conversation=ref(),
            sender_id="+54911",
            text="busco una camioneta",
            received_at=datetime(2026, 1, 15, tzinfo=UTC),
        ),
        OutboundMessage(conversation=ref(), text="tenemos dos disponibles"),
    ]

    prompt = decider.build_prompt(state_with(messages), context())

    rendered = "\n".join(str(message.content) for message in prompt[1:])
    assert "busco una camioneta" in rendered
    assert "tenemos dos disponibles" in rendered


async def test_decide_returns_the_structured_decision() -> None:
    payload = {"action": "respond", "reasoning": "answered", "reply": "hay dos camionetas"}
    model = StructuredFakeChatModel(responses=[], payload=payload)
    decider = LLMDecider(Settings(), model=model)

    decision = await decider.decide(state_with([]), context())

    assert isinstance(decision, Decision)
    assert decision.action == "respond"
    assert decision.reply == "hay dos camionetas"


async def test_decide_accepts_a_pydantic_payload() -> None:
    from pydantic import BaseModel

    class Payload(BaseModel):
        action: str
        reasoning: str
        tool: str | None = None
        tool_args: dict[str, Any] | None = None
        reply: str | None = None
        delegate: str | None = None

    model = StructuredFakeChatModel(
        responses=[], payload=Payload(action="handoff", reasoning="needs a human", delegate="sales")
    )
    decider = LLMDecider(Settings(), model=model)

    decision = await decider.decide(state_with([]), context())

    assert decision.action == "handoff"
    assert decision.delegate == "sales"


async def test_decide_hands_off_when_no_model_is_configured() -> None:
    decider = LLMDecider(Settings())

    decision = await decider.decide(state_with([]), context())

    assert decision.action == "handoff"
    assert decision.delegate == "human"
    assert "not configured" in decision.reasoning


async def test_decide_hands_off_when_the_model_fails() -> None:
    model = StructuredFakeChatModel(responses=[], failure=RuntimeError("quota exceeded"))
    decider = LLMDecider(Settings(), model=model)

    decision = await decider.decide(state_with([]), context())

    assert decision.action == "handoff"
    assert "quota exceeded" in decision.reasoning


async def test_decide_hands_off_when_the_payload_is_invalid() -> None:
    model = StructuredFakeChatModel(responses=[], payload={"action": "delete", "reasoning": "nope"})
    decider = LLMDecider(Settings(), model=model)

    decision = await decider.decide(state_with([]), context())

    assert decision.action == "handoff"
    assert "invalid decision" in decision.reasoning


async def test_compose_writes_the_reply_with_the_business_tone() -> None:
    model = FakeMessagesListChatModel(responses=[AIMessage(content="Tenemos dos camionetas.")])
    decider = LLMDecider(Settings(), model=model)

    reply = await decider.compose(state_with([]), context())

    assert reply == "Tenemos dos camionetas."


async def test_compose_without_a_model_uses_the_business_fallback_text() -> None:
    decider = LLMDecider(Settings())

    reply = await decider.compose(state_with([]), context())

    assert reply == BUSINESS.extra["fallback_reply"]


def test_scripted_decider_is_a_reply_composer() -> None:
    assert isinstance(ScriptedDecider(), ReplyComposer)


def test_prompt_renders_the_qualification_for_the_model() -> None:
    decider = LLMDecider(Settings(), model=StructuredFakeChatModel(responses=[]))

    prompt = decider.build_prompt(state_with([]), context())
    system = str(prompt[0].content)

    assert "55" in system
    assert BUSINESS.tone in system


@pytest.mark.parametrize("action", ["respond", "handoff", "use_tool"])
def test_valid_actions_are_accepted(action: str) -> None:
    decision = Decision(
        action=action,  # type: ignore[arg-type]
        reasoning="r",
        reply="x" if action == "respond" else None,
        tool="erp_stock" if action == "use_tool" else None,
    )

    assert decision.action == action


# --- the prompt folder ------------------------------------------------------


def test_system_prompt_is_rendered_from_the_prompt_folder() -> None:
    decider = LLMDecider(Settings(), model=StructuredFakeChatModel(responses=[]))

    system = str(decider.build_prompt(state_with([]), context())[0].content)

    assert "Si te preguntan si sos un bot o una inteligencia artificial, no lo niegues" in system
    assert "use_tool" in system


def test_system_prompt_carries_the_persona_and_the_honesty_rule() -> None:
    persona = BusinessProfile.from_markdown(PERSONA_DOC)
    decider = LLMDecider(Settings(), model=StructuredFakeChatModel(responses=[]))
    persona_context = DecisionContext(
        business=persona,
        skills=context().skills,
        contact=context().contact,
        qualification=qualification(),
        tools=context().tools,
    )

    system = str(decider.build_prompt(state_with([]), persona_context)[0].content)

    assert f"Sos {persona.agent_name}, {persona.agent_role}" in system
    assert "sos el asistente digital del equipo" in system
    assert "ofrecé pasar a una persona ahora mismo" in system
    assert "negá" not in system.casefold()


def test_reply_prompt_carries_the_responder_and_verifier_templates() -> None:
    from agent_kit.domain import ToolCallRecord, ToolStatus

    decider = LLMDecider(Settings(), model=StructuredFakeChatModel(responses=[]))
    state = state_with([])
    state["tool_call"] = ToolCallRecord(
        tool="erp_stock", args={"product": "camioneta"}, status=ToolStatus.ERROR
    )
    state["verification"] = {"status": "reintentar", "reason": "falta la cantidad"}

    system = str(decider.build_reply_prompt(state, context())[0].content)

    assert "Nada de listas con viñetas" in system
    assert "La herramienta erp_stock no devolvió un dato usable" in system
    assert "falta la cantidad" in system


def test_an_injected_library_replaces_the_wording(tmp_path: Path) -> None:
    library = library_with(tmp_path, "sistema", "Honestidad", "Transparencia total")
    decider = LLMDecider(Settings(), model=StructuredFakeChatModel(responses=[]), prompts=library)

    system = str(decider.build_prompt(state_with([]), context())[0].content)

    assert "Transparencia total" in system
    assert "## Honestidad" not in system


def library_with(tmp_path: Path, name: str, old: str, new: str) -> PromptLibrary:
    """A copy of the shipped templates with one string replaced."""
    import shutil

    from agent_kit.agent.prompts import PromptLibrary

    target = tmp_path / "prompts"
    shutil.copytree(Path("prompts"), target)
    path = target / f"{name}.md"
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new), encoding="utf-8")
    return PromptLibrary.load(target)
