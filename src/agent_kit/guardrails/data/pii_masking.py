"""Mask personal data before it leaves the process.

The audit log is the system of record and keeps the real value; what a log line or an
external trace shows is masked. ``mask_pii`` is the single entry point: it compiles
``pii_patterns`` from ``config/guardrails.yaml`` (phones, emails, DNI and CUIT by
default) and replaces every match with ``***``.

Two callers use it:

* :class:`PIIMaskingFilter` rewrites ``record.msg`` and ``record.args`` of every log
  record handled by the root logging handlers (``install_pii_masking`` wires it once);
* :func:`agent_kit.observability.tracing.mask_trace_text` masks the text handed to the
  external tracing exporter.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence

from agent_kit.guardrails.loader import DEFAULT_PII_PATTERNS

#: What replaces a piece of personal data.
MASK = "***"


def mask_pii(text: str, patterns: Sequence[str] | None = None) -> str:
    """Return ``text`` with every configured personal-data pattern replaced by ``***``."""
    if not text:
        return text
    compiled = patterns if patterns is not None else DEFAULT_PII_PATTERNS
    masked = text
    for pattern in compiled:
        masked = re.sub(pattern, MASK, masked, flags=re.IGNORECASE)
    return masked


def _mask_args(args: object, patterns: Sequence[str] | None = None) -> object:
    """Mask the string arguments of one log record, keeping its structure."""
    if isinstance(args, str):
        return mask_pii(args, patterns)
    if isinstance(args, tuple):
        return tuple(_mask_args(item, patterns) for item in args)
    if isinstance(args, dict):
        return {key: _mask_args(value, patterns) for key, value in args.items()}
    return args


class PIIMaskingFilter(logging.Filter):
    """Rewrite a log record in place so its handler never formats personal data."""

    def __init__(self, patterns: Sequence[str] | None = None) -> None:
        super().__init__()
        self._patterns = tuple(patterns) if patterns is not None else None

    def filter(self, record: logging.LogRecord) -> bool:
        """Always keep the record; only its text changes."""
        if isinstance(record.msg, str):
            record.msg = mask_pii(record.msg, self._patterns)
        if record.args:
            record.args = _mask_args(record.args, self._patterns)  # type: ignore[assignment]
        return True


def install_pii_masking(patterns: Sequence[str] | None = None) -> PIIMaskingFilter:
    """Attach the masking filter to every root handler, once.

    The worker and the gateway call it during startup. A handler that already carries
    the filter is left alone, so calling this twice does not mask the same line twice.
    """
    masking = PIIMaskingFilter(patterns)
    for handler in logging.getLogger().handlers:
        if not any(isinstance(existing, PIIMaskingFilter) for existing in handler.filters):
            handler.addFilter(masking)
    root = logging.getLogger()
    if not any(isinstance(existing, PIIMaskingFilter) for existing in root.filters):
        root.addFilter(masking)
    return masking


__all__ = [
    "MASK",
    "PIIMaskingFilter",
    "install_pii_masking",
    "mask_pii",
]
