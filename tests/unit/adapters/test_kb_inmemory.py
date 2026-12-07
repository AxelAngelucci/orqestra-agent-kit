"""Tests for the in-memory knowledge base (markdown split + offline retrieval)."""

from __future__ import annotations

from pathlib import Path

from tests.contract import suite as conformance

from agent_kit.adapters.kb.inmemory import InMemoryKnowledgeBase
from agent_kit.config import Settings
from agent_kit.ports import KnowledgeBase

KNOWLEDGE_DIR = Path(__file__).resolve().parents[3] / "config" / "knowledge"
DOCUMENTS = ("garantia-y-tramite.md", "financiamiento.md", "service-y-repuestos.md")


def test_inmemory_knowledge_base_satisfies_the_port() -> None:
    assert isinstance(InMemoryKnowledgeBase(KNOWLEDGE_DIR), KnowledgeBase)


def test_knowledge_base_ships_the_three_spanish_documents() -> None:
    names = {path.name for path in KNOWLEDGE_DIR.glob("*.md")}

    assert set(DOCUMENTS) <= names
    assert "README.md" in names, "the folder carries its own instructions"


async def test_knowledge_base_conformance() -> None:
    await conformance.check_knowledge_base(InMemoryKnowledgeBase(KNOWLEDGE_DIR), query="garantia")


def test_knowledge_base_splits_documents_by_heading() -> None:
    kb = InMemoryKnowledgeBase(KNOWLEDGE_DIR)

    assert len(kb.snippets) >= len(DOCUMENTS)
    assert {snippet.source for snippet in kb.snippets} == set(DOCUMENTS)
    assert all(snippet.text.strip() for snippet in kb.snippets)
    assert all(snippet.id for snippet in kb.snippets), "every snippet needs a stable id"
    assert len({snippet.id for snippet in kb.snippets}) == len(kb.snippets)


async def test_knowledge_base_matches_spanish_text_without_accents() -> None:
    kb = InMemoryKnowledgeBase(KNOWLEDGE_DIR)

    for query in ("garantia", "garantía"):
        snippets = await kb.search(query, k=2)
        assert snippets, f"{query!r} must find the warranty document"
        assert snippets[0].source == "garantia-y-tramite.md"

    financing = await kb.search("financiacion en cuotas", k=2)
    assert financing[0].source == "financiamiento.md"

    parts = await kb.search("repuestos originales", k=2)
    assert parts[0].source == "service-y-repuestos.md"


async def test_knowledge_base_respects_k_and_orders_by_score() -> None:
    kb = InMemoryKnowledgeBase(KNOWLEDGE_DIR)

    one = await kb.search("service", k=1)
    many = await kb.search("service", k=5)

    assert len(one) == 1
    assert len(many) <= 5
    scores = [snippet.score or 0.0 for snippet in many]
    assert scores == sorted(scores, reverse=True)
    assert all(score > 0 for score in scores)
    assert await kb.search("service", k=0) == []


async def test_knowledge_base_without_documents_returns_nothing(tmp_path: Path) -> None:
    kb = InMemoryKnowledgeBase(tmp_path / "missing")

    assert kb.snippets == []
    assert await kb.search("garantia") == []


async def test_knowledge_base_edge_case_query_returns_nothing() -> None:
    kb = InMemoryKnowledgeBase(KNOWLEDGE_DIR)

    assert await kb.search("xyzzy plugh", k=3) == []


def test_knowledge_base_uses_the_offline_retriever_without_an_llm_key() -> None:
    kb = InMemoryKnowledgeBase(KNOWLEDGE_DIR, settings=Settings())

    assert kb.uses_embeddings is False
    assert kb.embedding_model == "tfidf-fallback"


def test_knowledge_base_selects_openai_embeddings_when_a_key_is_configured() -> None:
    kb = InMemoryKnowledgeBase(KNOWLEDGE_DIR, settings=Settings(llm_api_key="sk-test"))

    assert kb.uses_embeddings is True
    assert kb.embedding_model == "openai"


async def test_knowledge_base_defaults_to_the_settings_config_dir() -> None:
    config_dir = KNOWLEDGE_DIR.parent
    kb = InMemoryKnowledgeBase(settings=Settings(business_config_dir=str(config_dir)))

    snippets = await kb.search("garantia", k=1)

    assert snippets and snippets[0].source == "garantia-y-tramite.md"
