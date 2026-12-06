"""Keeps the setup-business skill in sync with the configuration surface.

The skill is the guided setup for non-technical users. Every variable documented in
``config/env.example`` must be covered by its questionnaire, and every setting the
questionnaire writes to must still exist, so adding a setting without updating the
skill fails this test.
"""

from __future__ import annotations

import re
from pathlib import Path

from agent_kit.config import Settings

ROOT = Path(__file__).parents[2]
ENV_EXAMPLE = ROOT / "config" / "env.example"
SKILL_DIR = ROOT / ".agents" / "skills" / "setup-business"
SKILL_MD = SKILL_DIR / "SKILL.md"
QUESTIONNAIRE = SKILL_DIR / "references" / "questionnaire.md"
CLAUDE_POINTER = ROOT / ".claude" / "skills" / "setup-business" / "SKILL.md"

VARIABLE = re.compile(r"^#? ?([A-Z][A-Z0-9_]*)=", re.MULTILINE)
BACKTICKED = re.compile(r"`([A-Z][A-Z0-9_]*)`")


def env_example_variables() -> set[str]:
    return set(VARIABLE.findall(ENV_EXAMPLE.read_text(encoding="utf-8")))


def settings_fields() -> set[str]:
    return {name.upper() for name in Settings.model_fields}


def skill_text() -> str:
    return SKILL_MD.read_text(encoding="utf-8") + "\n" + QUESTIONNAIRE.read_text(encoding="utf-8")


def test_every_env_variable_is_covered_by_the_skill() -> None:
    covered = set(BACKTICKED.findall(skill_text()))
    missing = sorted(env_example_variables() - covered)
    assert not missing, (
        "config/env.example documents variables the setup skill never asks about; "
        f"add them to {QUESTIONNAIRE.relative_to(ROOT)}: {missing}"
    )


def test_every_setting_has_an_env_example_entry() -> None:
    missing = sorted(settings_fields() - env_example_variables())
    assert not missing, f"Settings fields missing from config/env.example: {missing}"


def test_skill_only_writes_settings_that_exist() -> None:
    compose_only = {"POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB", "API_PORT"}
    written = set(BACKTICKED.findall(QUESTIONNAIRE.read_text(encoding="utf-8")))
    unknown = sorted(written - settings_fields() - compose_only)
    assert not unknown, f"the questionnaire writes variables that do not exist: {unknown}"


def test_skill_frontmatter_and_pointer() -> None:
    text = SKILL_MD.read_text(encoding="utf-8")
    assert text.startswith("---\nname: setup-business\n")
    assert 'description: "Trigger:' in text
    pointer = CLAUDE_POINTER.read_text(encoding="utf-8")
    assert ".agents/skills/setup-business/SKILL.md" in pointer
