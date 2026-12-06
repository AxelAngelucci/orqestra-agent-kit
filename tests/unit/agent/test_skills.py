"""Loaders for ``config/NEGOCIO.md`` and the Spanish skill procedures."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from agent_kit.agent.skills import (
    Skill,
    SkillLibrary,
    load_business_profile,
    load_content,
)
from agent_kit.config import Settings
from agent_kit.domain import BusinessProfile


def test_business_profile_loader_keeps_the_raw_markdown() -> None:
    profile = load_business_profile(Path("config/NEGOCIO.md"))

    assert isinstance(profile, BusinessProfile)
    assert profile.name == "Concesionaria del Sur"
    assert profile.raw_markdown == Path("config/NEGOCIO.md").read_text(encoding="utf-8")
    assert "lunes a viernes" in " ".join(profile.hours)
    assert any("test drive" in service for service in profile.services)
    assert "cercano" in profile.tone
    assert profile.extra["handoff_message"].startswith("Te paso con una persona")


def test_business_profile_loader_reports_a_missing_file(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_business_profile(tmp_path / "NEGOCIO.md")


def test_skill_library_loads_every_shipped_procedure() -> None:
    library = SkillLibrary.from_directory(Path("config/skills"))

    assert {"qualify-lead", "build-quote", "reschedule-appointment", "handoff"} <= set(
        library.names()
    )
    for name in library.names():
        skill = library.get(name)
        assert skill is not None
        assert skill.description
        assert skill.triggers
        assert skill.body.strip()
        assert skill.raw


def test_skill_selects_by_trigger() -> None:
    library = SkillLibrary.from_directory(Path("config/skills"))

    selected = library.select("Necesito una cotización formal del sedan")

    assert [skill.name for skill in selected] == ["build-quote"]


def test_skill_selection_prefers_the_most_matching_skill() -> None:
    library = SkillLibrary.from_directory(Path("config/skills"))

    selected = library.select("Necesito un turno para el test drive, qué horarios tienen")

    assert selected[0].name == "reschedule-appointment"


def test_skill_selection_returns_nothing_without_a_match() -> None:
    library = SkillLibrary.from_directory(Path("config/skills"))

    assert library.select("zzz") == []


def test_skill_selection_is_limited() -> None:
    library = SkillLibrary.from_directory(Path("config/skills"))

    selected = library.select("quiero precio y turno y hablar con una persona", limit=2)

    assert len(selected) == 2


def test_unknown_skill_is_none() -> None:
    library = SkillLibrary.from_directory(Path("config/skills"))

    assert library.get("does-not-exist") is None


def test_skill_without_front_matter_raises(tmp_path: Path) -> None:
    path = tmp_path / "skills"
    path.mkdir()
    (path / "broken.md").write_text("# sin front matter\n", encoding="utf-8")

    with pytest.raises(ValueError, match="front matter"):
        SkillLibrary.from_directory(path)


def test_empty_skills_directory_is_an_empty_library(tmp_path: Path) -> None:
    path = tmp_path / "skills"
    path.mkdir()

    assert len(SkillLibrary.from_directory(path)) == 0


def test_follow_up_skill_carries_the_step_templates() -> None:
    library = SkillLibrary.from_directory(Path("config/skills"))

    skill = library.get("follow-up")

    assert skill is not None
    assert set(skill.extra["steps"]) == {"24", "72", "168"}


def test_load_content_reads_business_and_skills_from_settings() -> None:
    content = load_content(Settings(business_config_dir="config"))

    assert content.business.name == "Concesionaria del Sur"
    assert content.skills.get("handoff") is not None


def test_load_content_fails_loudly_when_the_business_file_is_missing(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match=r"NEGOCIO\.md"):
        load_content(Settings(business_config_dir=str(tmp_path)))


def test_skill_can_be_built_from_markdown_for_tests() -> None:
    raw = "---\nname: demo\ndescription: d\ntriggers: [hola]\n---\nel cuerpo\n"

    skill = Skill.from_markdown(raw, path=Path("demo.md"))

    assert skill.name == "demo"
    assert skill.triggers == ("hola",)
    assert skill.body.strip() == "el cuerpo"
    assert yaml.safe_load(raw.split("---")[1])["name"] == "demo"
