"""Keyword matching shared by the content rules (abuse, off-topic, honesty, ERP).

Business owners write plain Spanish words in ``config/guardrails.yaml``; the matcher
compares them accent- and case-insensitively against the customer text, on whole-word
boundaries, so ``salud`` does not fire on ``saludable`` and ``estúpido`` fires on
``estupido``. An entry may also be a regular expression, which is why the list is
compiled instead of compared verbatim.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence


def normalize(text: str) -> str:
    """Lowercase ``text`` and drop the accents, keeping the letters."""
    decomposed = unicodedata.normalize("NFD", text)
    stripped = "".join(char for char in decomposed if unicodedata.category(char) != "Mn")
    return stripped.casefold()


def compile_entries(entries: Sequence[str]) -> tuple[tuple[str, re.Pattern[str]], ...]:
    """Compile ``entries`` into ``(original, pattern)`` pairs, skipping empty ones."""
    compiled: list[tuple[str, re.Pattern[str]]] = []
    for entry in entries:
        pattern = normalize(entry).strip()
        if not pattern:
            continue
        compiled.append((entry, re.compile(rf"\b(?:{pattern})\b", re.IGNORECASE)))
    return tuple(compiled)


class KeywordSet:
    """A compiled list of keywords (or simple regular expressions)."""

    def __init__(self, entries: Sequence[str] = ()) -> None:
        self._entries = compile_entries(entries)

    def __bool__(self) -> bool:
        return bool(self._entries)

    @property
    def entries(self) -> tuple[str, ...]:
        """The configured entries, as written in the YAML file."""
        return tuple(entry for entry, _ in self._entries)

    def match(self, text: str) -> str | None:
        """Return the first entry that appears in ``text``, or ``None``."""
        if not text or not self._entries:
            return None
        haystack = normalize(text)
        for entry, pattern in self._entries:
            if pattern.search(haystack):
                return entry
        return None

    def matches(self, text: str) -> bool:
        """Whether any entry appears in ``text``."""
        return self.match(text) is not None


__all__ = ["KeywordSet", "compile_entries", "normalize"]
