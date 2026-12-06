"""Tool permissions: what the agent may run alone, with a human, or never.

``config/permissions.yaml`` has three sections:

```yaml
auto: [crm_*, kb_search]                 # exact names or fnmatch patterns
approval_required:                       # tool -> {parameter: max_value}
  erp_create_quote:
    total: 5000
blocked: [erp_delete_*]                  # exact names or fnmatch patterns
```

Anything not named by the policy is blocked: deny by default. MCP tools are matched
by their registered ``<server>__<tool>`` name, which is why the hooks and the policy
do not need to know where a tool came from. A pattern without ``__`` never matches
an MCP name: ``crm_*`` covers ``crm_add_note`` but not ``crm__delete_all``. Trust a
whole MCP server explicitly with a pattern such as ``docs__*``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

import yaml

_KNOWN_KEYS = frozenset({"auto", "approval_required", "blocked"})


@dataclass(frozen=True, slots=True)
class Allowed:
    """The tool may run without asking anyone."""

    reason: str = "allowed by policy"


@dataclass(frozen=True, slots=True)
class NeedsApproval:
    """A human must approve this tool call before it runs."""

    reason: str


@dataclass(frozen=True, slots=True)
class Blocked:
    """The tool must never run for this conversation."""

    reason: str


PreVerdict = Allowed | NeedsApproval | Blocked


def _names(value: Any, key: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    if isinstance(value, (list, tuple)) and all(isinstance(item, str) for item in value):
        return tuple(value)
    raise ValueError(f"{key} must be a list of tool names or patterns")


def _thresholds(value: Any) -> dict[str, dict[str, Decimal]]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise ValueError(
            "approval_required must map each tool to a mapping of parameter to threshold"
        )

    gates: dict[str, dict[str, Decimal]] = {}
    for tool, gate in value.items():
        if not isinstance(tool, str) or not isinstance(gate, Mapping):
            raise ValueError(
                "approval_required must map each tool to a mapping of parameter to threshold"
            )
        limits: dict[str, Decimal] = {}
        for parameter, threshold in gate.items():
            if not isinstance(parameter, str):
                raise ValueError("approval_required parameters must be strings")
            try:
                limits[parameter] = Decimal(str(threshold))
            except (InvalidOperation, TypeError) as exc:
                raise ValueError(
                    f"approval_required threshold for {tool}.{parameter} must be numeric"
                ) from exc
        gates[tool] = limits
    return gates


@dataclass(frozen=True, slots=True)
class PermissionPolicy:
    """Parsed ``config/permissions.yaml`` plus the decision logic."""

    auto: tuple[str, ...] = ()
    approval_required: dict[str, dict[str, Decimal]] = field(default_factory=dict)
    blocked: tuple[str, ...] = ()

    @classmethod
    def from_yaml(cls, path: str | Path) -> PermissionPolicy:
        """Load the policy from ``path``.

        Raises:
            FileNotFoundError: when the file does not exist.
            ValueError: when the file is not a mapping with the documented keys or a
                section has the wrong shape.
        """
        text = Path(path).read_text(encoding="utf-8")
        data = yaml.safe_load(text)
        return cls.from_mapping(data if data is not None else {})

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> PermissionPolicy:
        """Build the policy from an already parsed mapping."""
        if not isinstance(data, Mapping):
            raise ValueError("permissions must be a mapping with auto/blocked sections")
        unknown = sorted(set(data) - _KNOWN_KEYS)
        if unknown:
            raise ValueError(f"unknown permission keys: {', '.join(unknown)}")
        return cls(
            auto=_names(data.get("auto"), "auto"),
            approval_required=_thresholds(data.get("approval_required")),
            blocked=_names(data.get("blocked"), "blocked"),
        )

    def evaluate(self, tool: str, args: Mapping[str, Any] | None = None) -> PreVerdict:
        """Decide whether ``tool`` may run with ``args``."""
        if self._matches(tool, self.blocked):
            return Blocked(f"tool is blocked by policy: {tool}")

        gate = self._gate_for(tool)
        if gate is not None:
            return self._check_thresholds(tool, gate, args or {})

        if self._matches(tool, self.auto):
            return Allowed()
        return Blocked(f"tool not permitted by policy: {tool}")

    def _check_thresholds(
        self, tool: str, gate: Mapping[str, Decimal], args: Mapping[str, Any]
    ) -> PreVerdict:
        for parameter, threshold in gate.items():
            raw = args.get(parameter)
            if raw is None:
                return NeedsApproval(
                    f"tool {tool} requires approval: {parameter} is required to check the "
                    f"{threshold} threshold"
                )
            try:
                value = Decimal(str(raw))
            except (InvalidOperation, TypeError):
                return NeedsApproval(
                    f"tool {tool} requires approval: {parameter}={raw!r} is not comparable "
                    f"with the {threshold} threshold"
                )
            if value > threshold:
                return NeedsApproval(
                    f"tool {tool} requires approval: {parameter}={value} exceeds {threshold}"
                )
        return Allowed()

    def _gate_for(self, tool: str) -> Mapping[str, Decimal] | None:
        for name, gate in self.approval_required.items():
            if _pattern_matches(tool, name):
                return gate
        return None

    @staticmethod
    def _matches(tool: str, patterns: tuple[str, ...]) -> bool:
        return any(_pattern_matches(tool, pattern) for pattern in patterns)


def _pattern_matches(tool: str, pattern: str) -> bool:
    """Match ``tool`` against one policy pattern.

    MCP tool names carry ``<server>__<tool>``; a pattern without the ``__`` separator
    would silently whitelist (or block) a whole server, so it never matches them.
    """
    if "__" in tool and "__" not in pattern:
        return False
    return fnmatchcase(tool, pattern)


__all__ = ["Allowed", "Blocked", "NeedsApproval", "PermissionPolicy", "PreVerdict"]
