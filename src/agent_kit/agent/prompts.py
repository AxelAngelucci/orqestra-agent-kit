"""Prompt templates: every model-facing instruction lives in ``prompts/*.md``.

The folder is business content, not code. Each role owns one markdown file with a YAML
front matter (``name``, ``description``, ``variables``) and a body whose
``{{ variable }}`` placeholders the deployment fills at runtime. Placeholders may use
dotted paths (``{{ negocio.tono }}``) so a template reads like the business file it is
written for; the templates themselves carry no logic.

Rendering rules:

- a placeholder a template never declares fails the load, and a declared variable the
  body never uses does too, so the folder cannot drift;
- a sequence renders as a bullet list, a mapping as ``- key: value`` lines and ``None``
  as an empty value;
- a line whose placeholders are all empty is dropped, together with the markdown
  heading right above it, which lets one template cover optional sections;
- a value the caller forgets raises :class:`PromptError` naming the template and the
  variable, never a silently empty prompt.

``build_agent_service`` loads the folder once during startup, so a broken template
stops the deployment instead of failing mid-conversation.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from agent_kit.config import Settings
from agent_kit.domain.business import BusinessProfile

#: Folder that holds the templates, resolved next to the business content folder.
PROMPTS_DIR = "prompts"

_PATH = r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*"
_PLACEHOLDER = re.compile(r"{{\s*(?P<path>" + _PATH + r")\s*}}")
_HEADING = re.compile(r"^#{1,6}\s")

_FRONT_MATTER_ERROR = "prompt file needs a YAML front matter block delimited by ---"

#: Front matter keys with a meaning of their own; everything else is kept as-is.
_RESERVED_KEYS = frozenset({"name", "description", "variables", "steps"})


class PromptError(ValueError):
    """A prompt template is missing, malformed or lacks a variable."""


def placeholders(text: str) -> set[str]:
    """Every placeholder path used in ``text``."""
    return {match.group("path") for match in _PLACEHOLDER.finditer(text)}


def prompts_dir(settings: Settings) -> Path:
    """Resolve the prompts folder for ``settings``.

    ``PROMPTS_DIR`` (``Settings.prompts_dir``) is resolved next to the business
    content folder, so ``BUSINESS_CONFIG_DIR=/srv/agent/config`` looks in
    ``/srv/agent/prompts``; an absolute ``PROMPTS_DIR`` wins over that convention.
    """
    configured = Path(settings.prompts_dir or PROMPTS_DIR)
    if configured.is_absolute():
        return configured
    return Path(settings.business_config_dir or "config").parent / configured


def business_variables(business: BusinessProfile) -> dict[str, Any]:
    """The ``negocio.*`` variables a template can read from ``NEGOCIO.md``."""
    return {
        "nombre": business.name,
        "agent_name": business.agent_name,
        "agent_role": business.agent_role,
        "tono": business.tone,
        "servicios": business.services,
        "politicas": business.policies,
        "puede_prometer": business.what_it_may_promise,
        "deriva": business.what_it_escalates,
        "horarios": business.hours,
        "zona_horaria": business.timezone,
        "mensaje_ausencia": business.away_message,
        "mensaje_derivacion": business.extra.get("handoff_message") or "",
        "respuesta_alternativa": business.extra.get("fallback_reply") or "",
        "archivo": business.raw_markdown,
    }


@dataclass(frozen=True, slots=True)
class PromptTemplate:
    """One markdown template: metadata from the front matter plus its body."""

    name: str
    description: str
    variables: tuple[str, ...]
    body: str
    path: Path | None = None
    steps: dict[str, str] = field(default_factory=dict)
    extra: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_markdown(cls, text: str, *, path: Path | None = None) -> PromptTemplate:
        """Parse and validate one template file.

        Raises:
            PromptError: when the front matter is malformed, the name does not match
                the file name, or the declared variables and the placeholders differ.
        """
        metadata, body = _split_front_matter(text, path)
        name = _as_text(metadata.get("name"))
        if not name:
            raise PromptError(f"prompt file needs a name in the front matter: {_label(path)}")
        if path is not None and path.stem != name:
            raise PromptError(f"prompt `{name}` must live in `{name}.md`, found {_label(path)}")
        description = _as_text(metadata.get("description"))
        if not description:
            raise PromptError(f"prompt `{name}` needs a description in the front matter")

        steps = _as_steps(metadata.get("steps"), name)
        used = placeholders(body)
        for step in steps.values():
            used |= placeholders(step)
        declared = _as_variables(metadata.get("variables"), name)

        undeclared = sorted(used - set(declared))
        if undeclared:
            raise PromptError(
                f"prompt `{name}` uses variables it does not declare: {', '.join(undeclared)}"
            )
        unused = sorted(set(declared) - used)
        if unused:
            raise PromptError(
                f"prompt `{name}` declares variables no placeholder uses: {', '.join(unused)}"
            )

        extra = {key: value for key, value in metadata.items() if key not in _RESERVED_KEYS}
        return cls(
            name=name,
            description=description,
            variables=declared,
            body=body,
            path=path,
            steps=steps,
            extra=extra,
        )

    def placeholders(self) -> set[str]:
        """Every placeholder path the template uses, steps included."""
        used = placeholders(self.body)
        for step in self.steps.values():
            used |= placeholders(step)
        return used


@dataclass(frozen=True, slots=True)
class PromptLibrary:
    """The templates found in ``prompts/``."""

    templates: tuple[PromptTemplate, ...] = ()

    @classmethod
    def load(cls, directory: str | Path) -> PromptLibrary:
        """Load every ``*.md`` template in ``directory``, sorted by file name.

        Raises:
            PromptError: when the folder is missing or empty, or a template is invalid.
        """
        path = Path(directory)
        if not path.is_dir():
            raise PromptError(f"prompts folder not found: {path}")
        files = sorted(path.glob("*.md"))
        if not files:
            raise PromptError(f"no prompt templates in {path}")
        templates = tuple(
            PromptTemplate.from_markdown(file.read_text(encoding="utf-8"), path=file)
            for file in files
        )
        names = [template.name for template in templates]
        duplicates = {name for name in names if names.count(name) > 1}
        if duplicates:
            raise PromptError(f"duplicate prompt templates: {', '.join(sorted(duplicates))}")
        return cls(templates)

    def names(self) -> list[str]:
        """Loaded template names, sorted."""
        return sorted(template.name for template in self.templates)

    def get(self, name: str) -> PromptTemplate | None:
        """Return the template called ``name``, or ``None``."""
        for template in self.templates:
            if template.name == name:
                return template
        return None

    def __len__(self) -> int:
        return len(self.templates)

    def render(self, name: str, **variables: Any) -> str:
        """Render the body of template ``name`` with ``variables``.

        Raises:
            PromptError: when the template is unknown or a declared variable is missing.
        """
        template = self.get(name)
        if template is None:
            raise PromptError(f"unknown prompt template: {name}")
        return self.render_text(template.body, template=name, **variables)

    def render_text(self, text: str, *, template: str, **variables: Any) -> str:
        """Render ``text`` with the same rules as a template body.

        Used for the per-step messages a template keeps in its front matter.

        Raises:
            PromptError: when a placeholder has no value in ``variables``.
        """
        lines: list[str | None] = []
        for line in text.splitlines():
            matches = list(_PLACEHOLDER.finditer(line))
            rendered = _substitute(line, variables, template)
            if matches and not rendered.strip():
                lines.append(None)
                continue
            lines.extend(rendered.splitlines() or [""])
        return _tidy(lines)


@lru_cache(maxsize=1)
def default_prompts() -> PromptLibrary:
    """The templates shipped with the repository, loaded once.

    Hand-wired components (unit tests, one-off scripts) fall back to this; the
    deployment always receives the library ``build_agent_service`` loaded at startup.
    """
    return PromptLibrary.load(PROMPTS_DIR)


# --- rendering helpers ------------------------------------------------------


def _substitute(line: str, variables: Mapping[str, Any], template: str) -> str:
    def replace(match: re.Match[str]) -> str:
        return _as_block(_lookup(variables, match.group("path"), template))

    return _PLACEHOLDER.sub(replace, line)


def _lookup(variables: Mapping[str, Any], path: str, template: str) -> Any:
    current: Any = variables
    for part in path.split("."):
        if isinstance(current, Mapping) and part in current:
            current = current[part]
            continue
        raise PromptError(f"prompt `{template}` is missing variable `{path}`")
    return current


def _as_block(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip("\n")
    if isinstance(value, Mapping):
        return "\n".join(f"- {key}: {_as_block(item)}" for key, item in value.items())
    if isinstance(value, Sequence) and not isinstance(value, (bytes, bytearray)):
        return "\n".join(f"- {_as_block(item)}" for item in value)
    return str(value)


def _tidy(lines: list[str | None]) -> str:
    """Drop the headings of removed sections and collapse the empty lines.

    A line marked ``None`` was a placeholder without a value; the markdown heading
    that announced it goes away too, even with blank lines in between.
    """
    entries = list(lines)
    for index, entry in enumerate(entries):
        if entry is not None:
            continue
        previous = index - 1
        while previous >= 0:
            candidate = entries[previous]
            if candidate is not None and candidate.strip():
                break
            previous -= 1
        if previous >= 0 and _HEADING.match(str(entries[previous]).rstrip()):
            entries[previous] = None
    kept: list[str] = []
    for entry in entries:
        if entry is None:
            continue
        text = entry.rstrip()
        if not text and kept and not kept[-1]:
            continue
        kept.append(text)
    while kept and not kept[0]:
        kept.pop(0)
    while kept and not kept[-1]:
        kept.pop()
    return "\n".join(kept)


# --- front matter -----------------------------------------------------------


def _label(path: Path | None) -> str:
    return str(path) if path is not None else "<memory>"


def _split_front_matter(text: str, path: Path | None) -> tuple[dict[str, Any], str]:
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        raise PromptError(f"{_label(path)}: {_FRONT_MATTER_ERROR}")
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            raw_metadata = "".join(lines[1:index])
            body = "".join(lines[index + 1 :])
            break
    else:
        raise PromptError(f"{_label(path)}: {_FRONT_MATTER_ERROR}")

    try:
        metadata = yaml.safe_load(raw_metadata)
    except yaml.YAMLError as exc:
        raise PromptError(f"{_label(path)}: invalid YAML front matter: {exc}") from exc
    if metadata is None:
        metadata = {}
    if not isinstance(metadata, dict):
        raise PromptError(f"{_label(path)}: prompt front matter must be a mapping")
    return metadata, body


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    return value.strip() if isinstance(value, str) else str(value).strip()


def _as_variables(value: Any, name: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, (list, tuple)):
        raise PromptError(f"prompt `{name}` must declare its variables as a list")
    declared: dict[str, None] = {}
    for item in value:
        text = _as_text(item)
        if not text:
            raise PromptError(f"prompt `{name}` declares an empty variable name")
        declared.setdefault(text, None)
    return tuple(declared)


def _as_steps(value: Any, name: str) -> dict[str, str]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise PromptError(f"prompt `{name}` steps must be a mapping of step to message")
    return {str(key): _as_text(item) for key, item in value.items()}


__all__ = [
    "PROMPTS_DIR",
    "PromptError",
    "PromptLibrary",
    "PromptTemplate",
    "business_variables",
    "default_prompts",
    "placeholders",
    "prompts_dir",
]
