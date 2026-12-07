"""Business content loaders: ``config/NEGOCIO.md`` and the Spanish skill procedures.

``NEGOCIO.md`` is the business equivalent of ``CLAUDE.md``: it is injected verbatim
into the decision prompt. Skills are short procedures the decider selects per
conversation; they live as markdown with YAML front matter so a business owner can
edit them without touching code.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from agent_kit.agent.prompts import PromptLibrary, default_prompts, prompts_dir
from agent_kit.config import Settings
from agent_kit.domain.business import BusinessProfile

_FRONT_MATTER_ERROR = "skill file needs a YAML front matter block delimited by ---"


def fold(text: str) -> str:
    """Lowercase ``text`` and strip accents, so ``mañana`` matches ``manana``."""
    decomposed = unicodedata.normalize("NFKD", text)
    stripped = "".join(char for char in decomposed if not unicodedata.combining(char))
    return stripped.casefold()


def _split_front_matter(text: str) -> tuple[dict[str, Any], str]:
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        raise ValueError(_FRONT_MATTER_ERROR)
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            raw_metadata = "".join(lines[1:index])
            body = "".join(lines[index + 1 :])
            break
    else:
        raise ValueError(_FRONT_MATTER_ERROR)

    try:
        metadata = yaml.safe_load(raw_metadata)
    except yaml.YAMLError as exc:
        raise ValueError(f"invalid YAML front matter: {exc}") from exc
    if metadata is None:
        metadata = {}
    if not isinstance(metadata, dict):
        raise ValueError("skill front matter must be a mapping")
    return metadata, body


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    return value.strip() if isinstance(value, str) else str(value).strip()


def _as_triggers(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        items = [value]
    elif isinstance(value, (list, tuple)):
        items = [str(item) for item in value]
    else:
        raise ValueError("skill triggers must be a list of keywords")
    seen: dict[str, None] = {}
    for item in items:
        text = item.strip()
        if text:
            seen.setdefault(fold(text), None)
    return tuple(seen)


@dataclass(frozen=True, slots=True)
class Skill:
    """One procedure the decider may inject into the prompt."""

    name: str
    description: str = ""
    triggers: tuple[str, ...] = ()
    body: str = ""
    raw: str = ""
    path: Path | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_markdown(cls, text: str, *, path: Path | None = None) -> Skill:
        """Parse a skill file.

        Raises:
            ValueError: when the front matter is missing or malformed.
        """
        metadata, body = _split_front_matter(text)
        name = _as_text(metadata.get("name"))
        if not name:
            raise ValueError(f"skill file needs a name in the front matter: {path or '<memory>'}")
        extra = {
            key: value
            for key, value in metadata.items()
            if key not in {"name", "description", "triggers"}
        }
        return cls(
            name=name,
            description=_as_text(metadata.get("description")),
            triggers=_as_triggers(metadata.get("triggers")),
            body=body,
            raw=text,
            path=path,
            extra=extra,
        )

    @property
    def prompt_block(self) -> str:
        """The text injected into the decision prompt."""
        return f"## Skill: {self.name}\n{self.body.strip()}"


@dataclass(frozen=True, slots=True)
class SkillLibrary:
    """The skills found in ``config/skills`` plus trigger-based selection."""

    skills: tuple[Skill, ...] = ()

    @classmethod
    def from_directory(cls, directory: str | Path) -> SkillLibrary:
        """Load every ``*.md`` file in ``directory``, sorted by file name."""
        path = Path(directory)
        if not path.is_dir():
            return cls()
        skills = [
            Skill.from_markdown(file.read_text(encoding="utf-8"), path=file)
            for file in sorted(path.glob("*.md"))
        ]
        names = [skill.name for skill in skills]
        duplicates = {name for name in names if names.count(name) > 1}
        if duplicates:
            raise ValueError(f"duplicate skill names: {', '.join(sorted(duplicates))}")
        return cls(tuple(skills))

    def names(self) -> list[str]:
        """Loaded skill names."""
        return [skill.name for skill in self.skills]

    def get(self, name: str) -> Skill | None:
        """Return the skill called ``name``, or ``None``."""
        for skill in self.skills:
            if skill.name == name:
                return skill
        return None

    def __len__(self) -> int:
        return len(self.skills)

    def select(self, text: str, *, limit: int = 2) -> list[Skill]:
        """Return the skills whose triggers appear in ``text``, best match first."""
        haystack = fold(text)
        scored: list[tuple[int, int, Skill]] = []
        for index, skill in enumerate(self.skills):
            hits = sum(1 for trigger in skill.triggers if trigger in haystack)
            if hits:
                scored.append((-hits, index, skill))
        scored.sort(key=lambda item: (item[0], item[1]))
        return [skill for _, _, skill in scored[:limit]]

    def describe(self) -> str:
        """One-line catalogue of the available skills."""
        return "\n".join(f"- {skill.name}: {skill.description}" for skill in self.skills)


@dataclass(frozen=True, slots=True)
class Content:
    """Everything the agent needs to know about the business."""

    business: BusinessProfile
    skills: SkillLibrary
    #: The prompt templates (``prompts/*.md``) the agent renders at runtime.
    prompts: PromptLibrary = field(default_factory=default_prompts)


def load_business_profile(path: str | Path, *, default_timezone: str = "UTC") -> BusinessProfile:
    """Load ``NEGOCIO.md`` into a :class:`BusinessProfile`.

    ``default_timezone`` is the deployment zone, used when the file has no
    ``timezone`` key.

    Raises:
        FileNotFoundError: when the file does not exist.
        ValueError: when its YAML front matter or its schedule is malformed.
    """
    text = Path(path).read_text(encoding="utf-8")
    return BusinessProfile.from_markdown(text, default_timezone=default_timezone)


def load_content(settings: Settings) -> Content:
    """Load the business profile, the skills and the prompts from ``settings``.

    The business profile and the skills come from ``settings.business_config_dir``;
    the prompts live in ``prompts_dir(settings)``, by default the ``prompts/`` folder
    next to it.

    Raises:
        FileNotFoundError: when ``NEGOCIO.md`` is missing.
        PromptError: when the prompts folder is missing or a template is invalid.
    """
    base = Path(settings.business_config_dir)
    business_path = base / "NEGOCIO.md"
    if not business_path.is_file():
        raise FileNotFoundError(f"missing business file: {business_path}")
    return Content(
        business=load_business_profile(business_path, default_timezone=settings.business_timezone),
        skills=SkillLibrary.from_directory(base / "skills"),
        prompts=PromptLibrary.load(prompts_dir(settings)),
    )


def skills_from(settings: Settings) -> SkillLibrary:
    """Load only the skills directory (convenience for subagents)."""
    return SkillLibrary.from_directory(Path(settings.business_config_dir) / "skills")


def first_sentences(text: str, count: int = 1) -> str:
    """Join the first non-empty lines of ``text`` (used to summarise a transcript)."""
    lines: Sequence[str] = [line.strip() for line in text.splitlines() if line.strip()]
    return " ".join(lines[:count])


def joined(items: Iterable[str]) -> str:
    """Join ``items`` with ``"; "``, skipping empty values."""
    return "; ".join(item for item in items if item)


__all__ = [
    "Content",
    "Skill",
    "SkillLibrary",
    "fold",
    "load_business_profile",
    "load_content",
    "skills_from",
]
