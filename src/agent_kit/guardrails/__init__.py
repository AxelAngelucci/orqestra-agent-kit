"""Centralised guardrails (S11): every rule that protects the agent, in one package.

Layout
------
``base.py``
    The contract: :class:`Guardrail`, :class:`GuardrailDecision` and the ``permit`` /
    ``block`` / ``handoff`` / ``modify`` builders.
``context.py``
    :class:`GuardrailContext`, the frozen snapshot of one turn a rule judges.
``registry.py``
    :class:`GuardrailPipeline`, the four stages and the audit event of every decision.
``loader.py``
    :class:`GuardrailsConfig`, the business values read from ``config/guardrails.yaml``.
``factory.py``
    ``build_guardrail_pipeline``: which guardrail runs at which stage.
``inbound/``
    Before the graph: authenticity, blocked contacts, human in control, rate limits,
    availability, abuse, off-topic, ERP coverage.
``model/``
    Around the model: the loop cap (``MAX_ITERATIONS``) and the resilience guard
    (timeout, per-turn cap, daily call budget).
``content/``
    The keyword lists the content rules compile (abuse, off-topic).
``tool/``
    Around a tool call: the permission policy and the ERP availability rule.
``outbound/``
    Before storing and sending the reply: honesty, prices from the ERP and length.
``data/``
    What leaves the process (PII masking) and how long the trail lives (retention).
``ops/``
    Operator rules and worker duties: the admin token, dead letters, error alerts and
    the health heartbeat.
``evals/``
    Reserved for wave 3 (golden conversations and red-team cases).
"""

from __future__ import annotations

from agent_kit.guardrails.base import (
    BLOCK,
    HANDOFF,
    MODIFY,
    PERMIT,
    STAGES,
    DecisionAction,
    Guardrail,
    GuardrailDecision,
    Severity,
    Stage,
    block,
    guardrail_event,
    handoff,
    modify,
    permit,
)
from agent_kit.guardrails.context import GuardrailContext
from agent_kit.guardrails.loader import GuardrailsConfig, load_guardrails_config
from agent_kit.guardrails.registry import GuardrailOutcome, GuardrailPipeline

__all__ = [
    "BLOCK",
    "HANDOFF",
    "MODIFY",
    "PERMIT",
    "STAGES",
    "DecisionAction",
    "Guardrail",
    "GuardrailContext",
    "GuardrailDecision",
    "GuardrailOutcome",
    "GuardrailPipeline",
    "GuardrailsConfig",
    "Severity",
    "Stage",
    "block",
    "guardrail_event",
    "handoff",
    "load_guardrails_config",
    "modify",
    "permit",
]
