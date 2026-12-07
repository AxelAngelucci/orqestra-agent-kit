"""PII masking for logs and external tracing; the audit store keeps the real values."""

from __future__ import annotations

import io
import logging

from agent_kit.guardrails.data.pii_masking import PIIMaskingFilter, install_pii_masking, mask_pii
from agent_kit.observability.tracing import mask_trace_text


def test_the_filter_masks_a_log_record() -> None:
    stream = io.StringIO()
    logger = logging.getLogger("agent-kit-pii-test")
    logger.setLevel(logging.INFO)
    logger.handlers = [logging.StreamHandler(stream)]
    logger.propagate = False
    logger.handlers[0].addFilter(PIIMaskingFilter())

    logger.info("contacto %s tel %s", "ada@example.com", "+54 9 11 5555-0000")

    rendered = stream.getvalue()
    assert "ada@example.com" not in rendered
    assert "+54 9 11 5555-0000" not in rendered
    assert "***" in rendered


def test_install_pii_masking_is_idempotent_and_masks_root_handlers() -> None:
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    root = logging.getLogger()
    original = list(root.handlers)
    root.handlers = [handler]
    try:
        install_pii_masking()
        install_pii_masking()

        logging.getLogger("agent-kit-pii-root-test").warning("mail %s", "ada@example.com")

        assert "ada@example.com" not in stream.getvalue()
        assert len(handler.filters) == 1
    finally:
        root.handlers = original


def test_tracing_masks_pii_before_sending_it() -> None:
    assert mask_trace_text("cliente ada@example.com") == "cliente ***"


def test_masking_helper_is_the_documented_entry_point() -> None:
    assert mask_pii("DNI 30123456") == "DNI ***"
