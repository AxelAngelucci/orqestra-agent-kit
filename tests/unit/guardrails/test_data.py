"""Data guardrails: PII masking and the retention rule."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from agent_kit.guardrails.data.pii_masking import mask_pii
from agent_kit.guardrails.data.retention import (
    RETENTION,
    Retention,
    RetentionPruner,
    RetentionReport,
)
from agent_kit.guardrails.loader import GuardrailsConfig

NOW = datetime(2026, 1, 15, 12, 0, tzinfo=UTC)


@dataclass
class DeletableAudit:
    """An audit sink that implements the optional retention capability."""

    deleted: int = 2
    calls: list[datetime] = field(default_factory=list)

    async def delete_older_than(self, cutoff: datetime) -> int:
        self.calls.append(cutoff)
        return self.deleted


@dataclass
class PlainStore:
    """A store without the optional capability: pruning must skip it."""


class TestMaskPii:
    def test_an_email_is_masked(self) -> None:
        assert mask_pii("escribime a ada@example.com") == "escribime a ***"

    def test_a_phone_is_masked(self) -> None:
        assert mask_pii("mi número es +54 9 11 5555-0000") == "mi número es ***"

    def test_a_dni_is_masked(self) -> None:
        assert mask_pii("DNI 30123456") == "DNI ***"

    def test_a_cuit_is_masked(self) -> None:
        assert mask_pii("CUIT 20-30123456-7") == "CUIT ***"

    def test_plain_text_is_untouched(self) -> None:
        assert mask_pii("Hola, ¿tenés camionetas?") == "Hola, ¿tenés camionetas?"

    def test_the_pattern_list_is_configurable(self) -> None:
        assert mask_pii("token abc-123", patterns=[r"abc-\d+"]) == "token ***"

    def test_the_shipped_patterns_are_not_empty(self) -> None:
        assert GuardrailsConfig().pii_patterns


class TestRetentionPruner:
    async def test_it_prunes_every_sink_that_supports_it(self) -> None:
        audit = DeletableAudit(deleted=4)
        pruner = RetentionPruner(retention_days=365, audit=audit, store=PlainStore())

        report = await pruner.prune(NOW)

        assert report == RetentionReport(
            cutoff=NOW - timedelta(days=365),
            deleted_audit=4,
            deleted_transcripts=0,
            skipped=("store",),
        )
        assert audit.calls == [NOW - timedelta(days=365)]

    async def test_it_skips_sinks_without_the_capability(self) -> None:
        pruner = RetentionPruner(retention_days=30, audit=PlainStore(), store=PlainStore())

        report = await pruner.prune(NOW)

        assert report.deleted_audit == 0
        assert report.deleted_transcripts == 0
        assert report.skipped == ("audit", "store")

    async def test_the_default_retention_is_one_year(self) -> None:
        assert GuardrailsConfig().retention_days == 365


class TestRetentionGuardrail:
    async def test_the_rule_reports_what_it_pruned(self) -> None:
        audit = DeletableAudit(deleted=3)
        rule = Retention(RetentionPruner(retention_days=90, audit=audit, store=PlainStore()))

        report = await rule.apply(NOW)

        assert rule.name == RETENTION
        assert report.deleted_audit == 3
        assert report.cutoff == NOW - timedelta(days=90)
