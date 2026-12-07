"""End-to-end tests: the knowledge base loads every supported format and reports it.

The corpus is written to a temporary directory at test time (never inside the
repository) with the builders of ``test_kb_loaders``; ``tests/fixtures/knowledge``
documents the layout and what each file covers.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.unit.adapters.test_kb_loaders import (
    write_corrupt_pdf,
    write_csv,
    write_docx,
    write_json,
    write_jsonl,
    write_pdf,
    write_xlsx,
)

from agent_kit.adapters.kb import InMemoryKnowledgeBase
from agent_kit.adapters.kb.inmemory import load_documents_dir
from agent_kit.adapters.kb.loaders import SUPPORTED_EXTENSIONS
from agent_kit.config import Settings

MARKDOWN_DOCUMENT = """# Garantía y trámite

La garantía cubre 12 meses o 20.000 kilómetros.

## Trámite

Acercate con el DNI y la cédula del vehículo.
"""

FINANCING_DOCUMENT = """# Financiamiento

Planes de cuotas fijas con anticipo del veinte por ciento.
"""


def build_corpus(root: Path) -> Path:
    """Write one file per supported format plus one corrupt and one unsupported file."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "garantia.md").write_text(MARKDOWN_DOCUMENT, encoding="utf-8")
    (root / "notas.txt").write_text(
        "El taller trabaja con turno previo.\n\nAceptan transferencia bancaria.\n",
        encoding="utf-8",
    )
    write_pdf(root / "manual.pdf", ["Manual del Corolla\nAceite sintético cada 10.000 km.", ""])
    write_docx(root / "service.docx")
    write_xlsx(root / "precios.xlsx")
    write_csv(root / "lista.csv")
    write_json(root / "planes.json")
    write_jsonl(root / "faq.jsonl")
    write_corrupt_pdf(root / "roto.pdf")
    (root / "logo.xyz").write_bytes(b"\x00\x01\x02")
    nested = root / "sucursal"
    nested.mkdir()
    (nested / "financiamiento.md").write_text(FINANCING_DOCUMENT, encoding="utf-8")
    return root


@pytest.fixture
def corpus(tmp_path: Path) -> Iterator[Path]:
    """A knowledge directory with every supported format, one corrupt and one alien file."""
    yield build_corpus(tmp_path / "knowledge")


@pytest.fixture
def knowledge_base(corpus: Path) -> InMemoryKnowledgeBase:
    return InMemoryKnowledgeBase(corpus, settings=Settings())


def test_supported_extensions_are_exported_from_the_adapter() -> None:
    assert ".pdf" in SUPPORTED_EXTENSIONS and ".jsonl" in SUPPORTED_EXTENSIONS


def test_every_supported_format_produces_chunks(knowledge_base: InMemoryKnowledgeBase) -> None:
    sources = {snippet.source for snippet in knowledge_base.snippets}

    assert sources == {
        "garantia.md",
        "notas.txt",
        "manual.pdf",
        "service.docx",
        "precios.xlsx",
        "lista.csv",
        "planes.json",
        "faq.jsonl",
        "financiamiento.md",
    }


def test_chunks_are_unique_well_formed_and_bounded(knowledge_base: InMemoryKnowledgeBase) -> None:
    snippets = knowledge_base.snippets

    assert len({snippet.id for snippet in snippets}) == len(snippets)
    assert all(snippet.text.strip() for snippet in snippets)
    assert all(len(snippet.text) <= 1200 for snippet in snippets)


async def test_search_finds_content_from_every_format(
    knowledge_base: InMemoryKnowledgeBase,
) -> None:
    expectations = {
        "garantía DNI cédula": "garantia.md",
        "transferencia bancaria": "notas.txt",
        "aceite sintético": "manual.pdf",
        "repuestos originales": "service.docx",
        "cuotas anticipo": "financiamiento.md",
        "tarjeta cuotas": "faq.jsonl",
    }
    for query, source in expectations.items():
        snippets = await knowledge_base.search(query, k=3)
        assert snippets, f"{query!r} must match something"
        assert source in {snippet.source for snippet in snippets}, query


async def test_prices_keep_their_exact_text(knowledge_base: InMemoryKnowledgeBase) -> None:
    snippets = await knowledge_base.search("precio Corolla", k=6)

    texts = "\n".join(snippet.text for snippet in snippets)
    assert "precio: 1999.99" in texts
    assert "1999.9900000000002" not in texts
    assert "producto: Corolla; precio: 1999.99" in texts


def test_bad_files_are_skipped_without_raising(
    corpus: Path, knowledge_base: InMemoryKnowledgeBase
) -> None:
    report = knowledge_base.load_report()

    skipped = {entry.source: entry.reason for entry in report.skipped}
    assert skipped["roto.pdf"].startswith("cannot read PDF")
    assert skipped["logo.xyz"] == "unsupported extension"
    loaded = {entry.source for entry in report.loaded}
    assert "garantia.md" in loaded and "precios.xlsx" in loaded
    assert {"roto.pdf", "logo.xyz"}.isdisjoint(loaded)
    assert corpus.is_dir()


def test_load_report_counts_documents_and_chunks(knowledge_base: InMemoryKnowledgeBase) -> None:
    report = knowledge_base.load_report()

    by_source = {entry.source: entry for entry in report.loaded}
    assert by_source["garantia.md"].documents == 2
    assert by_source["garantia.md"].chunks == 2
    assert by_source["manual.pdf"].documents == 1
    assert by_source["precios.xlsx"].documents == 2
    assert sum(entry.chunks for entry in report.loaded) == len(knowledge_base.snippets)
    assert "garantia.md" in report.describe()


def test_skipped_files_are_logged_once_each(corpus: Path, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="agent_kit.adapters.kb.inmemory"):
        InMemoryKnowledgeBase(corpus, settings=Settings())

    lines = [record.getMessage() for record in caplog.records]
    skipped_lines = [line for line in lines if line.startswith("knowledge: skipping ")]
    assert len(skipped_lines) == 2
    assert any("roto.pdf" in line for line in skipped_lines)
    assert any("logo.xyz" in line for line in skipped_lines)


def test_folder_readme_is_not_indexed_as_business_knowledge(corpus: Path) -> None:
    (corpus / "README.md").write_text("# Carpeta de conocimiento\n\nDejá tus archivos acá.\n")
    (corpus / "sucursal" / "readme.md").write_text("# Sucursal\n\nArchivos de la sucursal.\n")

    knowledge_base = InMemoryKnowledgeBase(corpus, settings=Settings())

    assert knowledge_base.snippets
    assert "README.md" not in {snippet.source for snippet in knowledge_base.snippets}
    reasons = {entry.source: entry.reason for entry in knowledge_base.load_report().skipped}
    assert reasons["README.md"] == "folder README, not business knowledge"


def test_documents_in_nested_directories_are_loaded(corpus: Path) -> None:
    knowledge_base = InMemoryKnowledgeBase(corpus, settings=Settings())

    assert any(snippet.source == "financiamiento.md" for snippet in knowledge_base.snippets), (
        "the walk must be recursive"
    )


def test_missing_directory_loads_nothing(tmp_path: Path) -> None:
    knowledge_base = InMemoryKnowledgeBase(tmp_path / "missing", settings=Settings())

    assert knowledge_base.snippets == []
    assert knowledge_base.load_report().loaded == ()
    assert knowledge_base.load_report().skipped == ()


def test_empty_directory_loads_nothing(tmp_path: Path) -> None:
    (tmp_path / "empty").mkdir()

    knowledge_base = InMemoryKnowledgeBase(tmp_path / "empty", settings=Settings())

    assert knowledge_base.snippets == []
    assert knowledge_base.load_report().describe() == "no documents loaded"


def test_load_documents_dir_returns_chunks_and_report(corpus: Path) -> None:
    chunks, report = load_documents_dir(corpus, max_chars=1200)

    sources = {chunk.source for chunk in chunks}
    assert {"garantia.md", "precios.xlsx", "faq.jsonl"} <= sources
    assert sum(entry.chunks for entry in report.loaded) == len(chunks)


def test_markdown_chunk_text_keeps_the_heading_first(corpus: Path) -> None:
    knowledge_base = InMemoryKnowledgeBase(corpus, settings=Settings())

    snippet = next(
        snippet
        for snippet in knowledge_base.snippets
        if snippet.id == "garantia#garantia-y-tramite"
    )

    assert snippet.text.startswith("Garantía y trámite\n\n")
    assert "20.000 kilómetros" in snippet.text
