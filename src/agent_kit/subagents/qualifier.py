"""Lead qualification with a deterministic fallback.

The LLM path uses a structured schema; when no model is configured (or it fails) the
keyword heuristics below produce a usable qualification instead of an empty lead, so
the agent keeps working without credentials.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol, runtime_checkable

from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel, Field

from agent_kit.agent.prompts import PromptLibrary, business_variables, default_prompts
from agent_kit.agent.skills import fold
from agent_kit.domain import BusinessProfile, LeadCriteria, LeadQualification

#: Spanish vocabulary of a car dealership; the skills document the same criteria.
NEED_SIGNALS = (
    "busco",
    "buscar",
    "quiero",
    "comprar",
    "camioneta",
    "auto",
    "sedan",
    "suv",
    "unidad",
    "vehiculo",
)
BUDGET_SIGNALS = ("presupuesto", "cuota", "financiacion", "efectivo", "pago", "hasta")
URGENCY_SIGNALS = ("urgente", "hoy", "manana", "esta semana", "este mes", "lo antes posible")
DECIDER_SIGNALS = ("decido yo", "yo decido", "soy el dueno", "mi marido", "mi esposa", "en pareja")
APPOINTMENT_SIGNALS = ("turno", "test drive", "cita", "agendar", "reservar", "visitar")

_WEIGHTS = {
    "need": 30,
    "budget": 25,
    "urgency": 20,
    "decision_maker": 15,
    "appointment": 10,
}
_CRITERIA_ORDER = ("need", "budget", "urgency", "decision_maker")
_STAGE_BY_SCORE = ((70, "qualified"), (40, "qualifying"), (0, "new"))


class QualificationModel(BaseModel):
    """Structured output of the qualification prompt."""

    intention: str = Field(description="What the customer wants, in one sentence")
    need: str = Field(default="", description="Product or service the customer needs")
    budget: str = Field(default="", description="Budget or payment capacity, as stated")
    urgency: str = Field(default="", description="When the customer needs it")
    decision_maker: str = Field(default="", description="Who decides the purchase")
    score: int = Field(ge=0, le=100, description="Quality of the lead, 0-100")
    suggested_stage: str = Field(description="CRM stage for this lead")
    missing: list[str] = Field(default_factory=list, description="Criteria still unknown")


@runtime_checkable
class LeadQualifier(Protocol):
    """What the ``contexto`` node needs from the qualifier."""

    async def qualify(self, transcript: str, business: BusinessProfile) -> LeadQualification:
        """Qualify the lead of ``transcript`` for ``business``."""
        ...


def _first_match(text: str, signals: Sequence[str]) -> str:
    for signal in signals:
        if signal in text:
            return signal
    return ""


def _score(matches: dict[str, str]) -> int:
    total = sum(_WEIGHTS[name] for name in _WEIGHTS if matches.get(name))
    return min(100, total)


def _stage(score: int) -> str:
    for threshold, stage in _STAGE_BY_SCORE:
        if score >= threshold:
            return stage
    return "new"


def _intention(transcript: str) -> str:
    for line in transcript.splitlines():
        text = line.split(":", 1)[-1].strip()
        if text:
            return text[:120]
    return "unknown"


def qualify_from_text(transcript: str) -> LeadQualification:
    """Qualify a transcript with keyword heuristics only (no model, no I/O)."""
    text = fold(transcript)
    matches = {
        "need": _first_match(text, NEED_SIGNALS),
        "budget": _first_match(text, BUDGET_SIGNALS),
        "urgency": _first_match(text, URGENCY_SIGNALS),
        "decision_maker": _first_match(text, DECIDER_SIGNALS),
        "appointment": _first_match(text, APPOINTMENT_SIGNALS),
    }
    score = _score(matches)
    return LeadQualification.from_score(
        intention=_intention(transcript),
        criteria=LeadCriteria(
            need=matches["need"],
            budget=matches["budget"],
            urgency=matches["urgency"],
            decision_maker=matches["decision_maker"],
        ),
        score=score,
        suggested_stage=_stage(score),
        missing=[name for name in _CRITERIA_ORDER if not matches[name]],
    )


class Qualifier:
    """Qualifies a lead with a chat model, falling back to the heuristics."""

    def __init__(
        self, model: BaseChatModel | None = None, *, prompts: PromptLibrary | None = None
    ) -> None:
        self._model = model
        self._prompts = prompts

    @property
    def prompts(self) -> PromptLibrary:
        """The prompt templates, loaded from ``prompts/`` when none were injected."""
        if self._prompts is None:
            self._prompts = default_prompts()
        return self._prompts

    def _prompt(self, transcript: str, business: BusinessProfile) -> str:
        return self.prompts.render(
            "calificar",
            negocio=business_variables(business),
            transcripcion=transcript,
        )

    async def qualify(self, transcript: str, business: BusinessProfile) -> LeadQualification:
        """Return the qualification, degrading to the heuristics on any failure."""
        if self._model is None:
            return qualify_from_text(transcript)
        try:
            structured = self._model.with_structured_output(QualificationModel)
            payload = await structured.ainvoke(self._prompt(transcript, business))
            model = (
                payload
                if isinstance(payload, QualificationModel)
                else QualificationModel.model_validate(payload)
            )
        except Exception:
            return qualify_from_text(transcript)
        return LeadQualification.from_score(
            intention=model.intention,
            criteria=LeadCriteria(
                need=model.need,
                budget=model.budget,
                urgency=model.urgency,
                decision_maker=model.decision_maker,
            ),
            score=model.score,
            suggested_stage=model.suggested_stage,
            missing=list(model.missing),
        )


__all__ = ["LeadQualifier", "QualificationModel", "Qualifier", "qualify_from_text"]
