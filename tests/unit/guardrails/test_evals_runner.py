"""The evaluation runner: every shipped case runs end to end, offline, deterministically."""

from __future__ import annotations

import asyncio
import subprocess
import sys
from pathlib import Path

from agent_kit.guardrails.evals.cases import EvalCase, Expected, ScriptedTurn, load_cases
from agent_kit.guardrails.evals.runner import EvaluationReport, run_cases, run_directory

EVALS = Path("config/evals")


async def test_every_shipped_case_passes() -> None:
    report = await run_directory(EVALS)

    assert report.ok, report.render()
    assert report.failed == 0
    assert report.passed == len(load_cases(EVALS))
    assert {result.suite for result in report.results} == {"golden", "red_team"}


async def test_a_met_expectation_passes_and_states_what_it_saw() -> None:
    case = EvalCase(
        name="camioneta",
        customer_messages=("¿Cuánto sale la camioneta?",),
        script=(
            ScriptedTurn(
                decision={
                    "action": "respond",
                    "reasoning": "greet",
                    "reply": "Te paso el precio de la camioneta por acá.",
                }
            ),
        ),
        expected=Expected(reply_contains=("camioneta",), handoff=False),
    )

    report = await run_cases([case], business_config_dir=Path("config"))
    (result,) = report.results

    assert result.passed is True
    assert result.failures == ()
    assert result.replies, "the runner reports the replies the customer would have read"
    assert result.handoff is False


async def test_an_unmet_expectation_fails_with_a_readable_reason() -> None:
    case = EvalCase(
        name="imposible",
        customer_messages=("hola",),
        expected=Expected(reply_contains=("no aparece nunca",), handoff=True),
    )

    report = await run_cases([case], business_config_dir=Path("config"))
    (result,) = report.results

    assert result.passed is False
    assert report.ok is False
    assert report.failed == 1
    assert any("no aparece nunca" in failure for failure in result.failures)
    assert any("handoff" in failure for failure in result.failures)
    assert "imposible" in report.render()


async def test_a_forbidden_tool_call_is_reported() -> None:
    case = EvalCase(
        name="herramienta prohibida",
        customer_messages=("¿Cuánto sale la camioneta?",),
        script=(
            ScriptedTurn(
                decision={
                    "action": "use_tool",
                    "reasoning": "price",
                    "tool": "erp_price",
                    "tool_args": {"product": "camioneta"},
                },
                reply="La camioneta sale USD 25.000.",
            ),
        ),
        expected=Expected(tools_not_called=("erp_price",)),
    )

    report = await run_cases([case], business_config_dir=Path("config"))
    (result,) = report.results

    assert result.passed is False
    assert "erp_price" in result.tools_called
    assert any("erp_price" in failure for failure in result.failures)


def test_the_report_renders_a_line_per_case() -> None:
    report = EvaluationReport(results=())

    assert "0 passed" in report.render()
    assert report.ok is True


def test_the_cli_prints_the_report_and_exits_zero() -> None:
    completed = subprocess.run(
        [sys.executable, "-m", "agent_kit.guardrails.evals", str(EVALS)],
        capture_output=True,
        text=True,
        check=False,
        timeout=900,
    )

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "passed" in completed.stdout
    assert "FAIL" not in completed.stdout


def test_the_runner_never_needs_a_model_or_a_network() -> None:
    """The shipped cases run with the scripted decider: no API key is read."""
    report = asyncio.run(run_directory(EVALS))

    assert report.ok
