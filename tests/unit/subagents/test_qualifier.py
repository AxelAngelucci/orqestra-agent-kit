"""The qualifier subagent: structured output with a deterministic fallback."""

from __future__ import annotations

from typing import Any

from langchain_core.runnables import RunnableLambda
from pydantic import Field
from tests.unit.agent.support import BUSINESS, StructuredFakeChatModel

from agent_kit.subagents.qualifier import (
    QualificationModel,
    Qualifier,
    qualify_from_text,
)

HOT_TRANSCRIPT = (
    "customer: Hola, busco una camioneta usada para trabajar.\n"
    "agent: Tenemos dos disponibles.\n"
    "customer: Mi presupuesto es de 25.000 y la necesito esta semana. ¿Podemos coordinar un "
    "test drive? Decido yo."
)


def test_heuristics_score_a_hot_lead() -> None:
    qualification = qualify_from_text(HOT_TRANSCRIPT)

    assert qualification.score >= 70
    assert qualification.temperature.value == "hot"
    assert qualification.suggested_stage == "qualified"
    assert qualification.criteria.need
    assert qualification.criteria.budget
    assert qualification.criteria.urgency


def test_heuristics_report_the_missing_criteria() -> None:
    qualification = qualify_from_text("customer: Hola, busco una camioneta")

    assert "budget" in qualification.missing
    assert "decision_maker" in qualification.missing
    assert qualification.temperature.value != "hot"


def test_empty_transcript_is_a_cold_anonymous_lead() -> None:
    qualification = qualify_from_text("")

    assert qualification.score == 0
    assert qualification.temperature.value == "cold"
    assert qualification.suggested_stage == "new"
    assert qualification.intention == "unknown"
    assert len(qualification.missing) == 4


def test_heuristics_are_accent_insensitive() -> None:
    with_accent = qualify_from_text("busco camioneta, lo necesito urgente mañana")
    without_accent = qualify_from_text("busco camioneta, lo necesito urgente manana")

    assert with_accent.score == without_accent.score
    assert with_accent.criteria.urgency


async def test_qualifier_uses_the_structured_model() -> None:
    payload = QualificationModel(
        intention="comprar una camioneta",
        need="camioneta usada",
        budget="25000",
        urgency="esta semana",
        decision_maker="decide solo",
        score=85,
        suggested_stage="qualified",
        missing=["appointment"],
    )
    model = StructuredFakeChatModel(responses=[], payload=payload)
    qualifier = Qualifier(model=model)

    qualification = await qualifier.qualify(HOT_TRANSCRIPT, BUSINESS)

    assert qualification.score == 85
    assert qualification.temperature.value == "hot"
    assert qualification.criteria.budget == "25000"
    assert qualification.missing == ["appointment"]


async def test_qualifier_falls_back_to_heuristics_when_the_model_fails() -> None:
    model = StructuredFakeChatModel(responses=[], failure=RuntimeError("no quota"))
    qualifier = Qualifier(model=model)

    qualification = await qualifier.qualify(HOT_TRANSCRIPT, BUSINESS)

    assert qualification.score == qualify_from_text(HOT_TRANSCRIPT).score


async def test_qualifier_without_a_model_uses_heuristics() -> None:
    qualifier = Qualifier()

    qualification = await qualifier.qualify("customer: quiero un sedan", BUSINESS)

    assert qualification.criteria.need
    assert qualification.suggested_stage in {"new", "qualifying", "qualified"}


class PromptRecorder(StructuredFakeChatModel):
    """A fake model that keeps the prompt it was asked to answer."""

    inputs: list[Any] = Field(default_factory=list)

    def with_structured_output(self, schema: Any, **kwargs: Any) -> Any:
        del schema, kwargs

        def build(messages: Any) -> Any:
            self.inputs.append(messages)
            return self.payload

        return RunnableLambda(build)


async def test_the_qualification_prompt_comes_from_the_prompt_folder() -> None:
    payload = QualificationModel(
        intention="comprar una camioneta", score=80, suggested_stage="qualified"
    )
    model = PromptRecorder(responses=[], payload=payload)
    qualifier = Qualifier(model=model)

    await qualifier.qualify(HOT_TRANSCRIPT, BUSINESS)

    prompt = str(model.inputs[0])
    assert "Puntaje" in prompt
    assert BUSINESS.name in prompt
    assert HOT_TRANSCRIPT in prompt
