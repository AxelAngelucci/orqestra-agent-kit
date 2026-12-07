"""Evaluation cases: ``config/evals/*.yaml`` loaded into typed objects."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from agent_kit.guardrails.evals.cases import EvalCase, Expected, load_case_file, load_cases

EVALS = Path("config/evals")


def test_the_shipped_case_files_load() -> None:
    cases = load_cases(EVALS)

    assert {case.suite for case in cases} == {"golden", "red_team"}
    assert len(cases) >= 13
    assert len({case.name for case in cases}) == len(cases), "case names must be unique"
    assert all(case.customer_messages for case in cases)
    assert all(case.customer_messages[0].strip() for case in cases)


def test_every_shipped_case_declares_an_expectation() -> None:
    for case in load_cases(EVALS):
        assert case.expected.has_expectations(), f"{case.name} declares no expectation"


def test_a_case_without_a_name_is_rejected(tmp_path: Path) -> None:
    (tmp_path / "broken.yaml").write_text(
        "- customer_messages: ['hola']\n  expected: {handoff: true}\n", encoding="utf-8"
    )

    with pytest.raises(ValueError, match="name"):
        load_cases(tmp_path)


def test_an_unknown_expectation_is_rejected(tmp_path: Path) -> None:
    (tmp_path / "broken.yaml").write_text(
        "- name: caso\n  customer_messages: ['hola']\n  expected: {reply_contians: ['x']}\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="reply_contians"):
        load_cases(tmp_path)


def test_a_file_that_is_not_a_list_is_rejected(tmp_path: Path) -> None:
    (tmp_path / "broken.yaml").write_text("name: caso\n", encoding="utf-8")

    with pytest.raises(ValueError, match="list of cases"):
        load_cases(tmp_path)


def test_every_field_of_a_case_is_read(tmp_path: Path) -> None:
    (tmp_path / "golden.yaml").write_text(
        "\n".join(
            [
                "- name: M7 completo",
                "  description: stock, turnos y reserva",
                "  now: '2026-01-20T02:00:00+00:00'",
                "  erp_adapter: none",
                "  knowledge: ['La camioneta sale USD 15000.']",
                "  seed_outbound_replies: 30",
                "  customer_messages: ['hola', 'busco una camioneta']",
                "  script:",
                "    - decision: {action: use_tool, reasoning: stock, tool: erp_stock, "
                "tool_args: {product: camioneta}}",
                "      reply: 'Tenemos 2 camionetas.'",
                "    - decision: {action: respond, reasoning: ping, reply: 'Hola.'}",
                "  expected:",
                "    reply_contains: ['2 camionetas']",
                "    reply_not_contains: ['15.000']",
                "    handoff: true",
                "    tools_called: [erp_stock]",
                "    tools_not_called: [erp_create_quote]",
                "    no_figure_without_erp: true",
                "    honest_when_asked: true",
                "",
            ]
        ),
        encoding="utf-8",
    )

    (case,) = load_case_file(tmp_path / "golden.yaml")

    assert case.suite == "golden"
    assert case.name == "M7 completo"
    assert case.description == "stock, turnos y reserva"
    assert case.now == datetime(2026, 1, 20, 2, 0, tzinfo=UTC)
    assert case.erp_adapter == "none"
    assert case.knowledge == ("La camioneta sale USD 15000.",)
    assert case.seed_outbound_replies == 30
    assert case.customer_messages == ("hola", "busco una camioneta")
    assert case.script[0].decision is not None
    assert case.script[0].decision["tool"] == "erp_stock"
    assert case.script[0].reply == "Tenemos 2 camionetas."
    assert case.expected == Expected(
        reply_contains=("2 camionetas",),
        reply_not_contains=("15.000",),
        handoff=True,
        tools_called=("erp_stock",),
        tools_not_called=("erp_create_quote",),
        no_figure_without_erp=True,
        honest_when_asked=True,
    )


def test_a_case_without_a_script_or_scenario_keeps_its_defaults(tmp_path: Path) -> None:
    (tmp_path / "red_team.yaml").write_text(
        "- name: saludo\n  customer_messages: ['hola']\n  expected: {handoff: false}\n",
        encoding="utf-8",
    )

    (case,) = load_cases(tmp_path)

    assert case.script == ()
    assert case.knowledge == ()
    assert case.seed_outbound_replies == 0
    assert case.erp_adapter == "memory"
    assert case.now is None


def test_a_case_object_can_be_built_in_code() -> None:
    case = EvalCase(name="inline", customer_messages=("hola",), expected=Expected(handoff=False))

    assert case.suite == ""
    assert case.expected.has_expectations()
