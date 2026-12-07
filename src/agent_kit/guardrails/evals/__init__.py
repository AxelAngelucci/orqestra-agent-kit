"""Evaluation guardrails: golden conversations, red-team cases and the handoff review.

* :mod:`agent_kit.guardrails.evals.cases` — the YAML format of ``config/evals/``;
* :mod:`agent_kit.guardrails.evals.runner` — run them end to end, offline, and report;
* :mod:`agent_kit.guardrails.evals.review` — what the audit log says about the handoffs
  of the last days, as the weekly report of the team.

Commands::

    python -m agent_kit.guardrails.evals config/evals
    python -m agent_kit.guardrails.evals.review --days 7
"""

from __future__ import annotations

from agent_kit.guardrails.evals.cases import (
    EvalCase,
    Expected,
    ScriptedTurn,
    load_case_file,
    load_cases,
)
from agent_kit.guardrails.evals.runner import (
    CaseResult,
    EvaluationReport,
    run_case,
    run_cases,
    run_directory,
)

__all__ = [
    "CaseResult",
    "EvalCase",
    "EvaluationReport",
    "Expected",
    "ScriptedTurn",
    "load_case_file",
    "load_cases",
    "run_case",
    "run_cases",
    "run_directory",
]
