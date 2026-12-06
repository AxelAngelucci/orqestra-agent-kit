"""Business profile loaded from ``config/NEGOCIO.md``.

The file is the business equivalent of ``CLAUDE.md``: markdown prose plus an
optional YAML front matter with the machine-readable facts the agent must respect.
The raw text is kept verbatim because it is injected into prompts.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

import yaml

_FRONT_MATTER = re.compile(
    r"\A---[ \t]*\r?\n(?P<metadata>.*?)\r?\n---[ \t]*(?:\r?\n|\Z)",
    re.DOTALL,
)

_KNOWN_KEYS = frozenset(
    {
        "name",
        "hours",
        "services",
        "policies",
        "tone",
        "what_it_may_promise",
        "what_it_escalates",
    }
)


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    return str(value).strip()


def _list_items(value: Any) -> list[str]:
    if isinstance(value, dict):
        return [f"{key}: {_as_text(item)}" for key, item in value.items()]
    if isinstance(value, str):
        return [line.strip() for line in value.splitlines() if line.strip()]
    if isinstance(value, (list, tuple)):
        items: list[str] = []
        for item in value:
            items.extend(_list_items(item))
        return items
    text = _as_text(value)
    return [text] if text else []


def _as_list(value: Any) -> list[str]:
    return _list_items(value)


def _as_hours(value: Any) -> dict[str, str]:
    if isinstance(value, dict):
        return {str(key): text for key, item in value.items() if (text := _as_text(item))}
    if isinstance(value, str):
        text = value.strip()
        return {"default": text} if text else {}
    if isinstance(value, (list, tuple)):
        text = ", ".join(_list_items(value))
        return {"default": text} if text else {}
    text = _as_text(value)
    return {"default": text} if text else {}


def _split_front_matter(text: str) -> tuple[dict[str, Any], str]:
    """Split ``text`` into YAML metadata and markdown body."""
    if not text.startswith("---"):
        return {}, text

    match = _FRONT_MATTER.match(text)
    if match is None:
        return {}, text

    try:
        metadata = yaml.safe_load(match.group("metadata"))
    except yaml.YAMLError as exc:
        raise ValueError(f"invalid YAML front matter: {exc}") from exc

    if metadata is None:
        metadata = {}
    if not isinstance(metadata, dict):
        raise ValueError("front matter must be a mapping of keys to values")

    return metadata, text[match.end() :]


@dataclass(frozen=True, slots=True)
class BusinessProfile:
    """What the agent knows about the business it represents."""

    name: str = ""
    hours: dict[str, str] = field(default_factory=dict)
    services: list[str] = field(default_factory=list)
    policies: list[str] = field(default_factory=list)
    tone: str = ""
    what_it_may_promise: list[str] = field(default_factory=list)
    what_it_escalates: list[str] = field(default_factory=list)
    raw_markdown: str = ""
    body: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_markdown(cls, text: str) -> BusinessProfile:
        """Parse ``NEGOCIO.md`` content.

        Raises:
            ValueError: when the optional YAML front matter is malformed or is not
                a mapping.
        """
        metadata, body = _split_front_matter(text)
        known = {key: metadata[key] for key in _KNOWN_KEYS if key in metadata}
        extra = {key: value for key, value in metadata.items() if key not in _KNOWN_KEYS}

        return cls(
            name=_as_text(known.get("name")),
            hours=_as_hours(known.get("hours")),
            services=_as_list(known.get("services")),
            policies=_as_list(known.get("policies")),
            tone=_as_text(known.get("tone")),
            what_it_may_promise=_as_list(known.get("what_it_may_promise")),
            what_it_escalates=_as_list(known.get("what_it_escalates")),
            raw_markdown=text,
            body=body,
            extra=extra,
        )


__all__ = ["BusinessProfile"]
