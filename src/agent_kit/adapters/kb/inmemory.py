"""In-memory knowledge base: markdown documents, heading chunks, offline retrieval.

The adapter loads every ``*.md`` file of a directory (``config/knowledge`` in the
boilerplate), splits each document into one chunk per heading, and answers
``search`` with the best matching chunks.

Two retrievers, one interface:

* when ``Settings.llm_api_key`` is set the chunks are embedded with
  ``langchain_openai.OpenAIEmbeddings`` and queries are matched by cosine
  similarity (dense retrieval, best recall on paraphrases);
* otherwise a deterministic TF-IDF cosine over accent-folded tokens is used, so the
  boilerplate, the test suite and an air-gapped demo work without an API key.

The Spanish business documents are the content; the code is English.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from agent_kit.config import Settings, get_settings
from agent_kit.domain.knowledge import Snippet

#: Subdirectory of ``Settings.business_config_dir`` holding the markdown files.
KNOWLEDGE_SUBDIR = "knowledge"

#: Embedding model used when ``Settings.llm_api_key`` is set.
EMBEDDING_MODEL = "text-embedding-3-small"

_HEADING = re.compile(r"^(#{1,6})[ \t]+(?P<title>.+?)[ \t]*#*[ \t]*$", re.MULTILINE)
_WORD = re.compile(r"[^a-z0-9]+")

#: Ignored when scoring: very common Spanish/English words carry no signal.
STOPWORDS: frozenset[str] = frozenset(
    {
        "a",
        "al",
        "algo",
        "and",
        "are",
        "con",
        "como",
        "cual",
        "cuando",
        "de",
        "del",
        "donde",
        "dos",
        "el",
        "es",
        "esa",
        "ese",
        "esta",
        "este",
        "for",
        "hay",
        "la",
        "las",
        "le",
        "lo",
        "los",
        "mas",
        "me",
        "mi",
        "muy",
        "no",
        "nos",
        "o",
        "para",
        "per",
        "pero",
        "por",
        "que",
        "se",
        "sin",
        "sobre",
        "son",
        "su",
        "sus",
        "the",
        "tu",
        "tus",
        "un",
        "una",
        "uno",
        "y",
        "ya",
    }
)


@dataclass(frozen=True, slots=True)
class _Chunk:
    """One heading section of one document."""

    id: str
    text: str
    source: str


class InMemoryKnowledgeBase:
    """``KnowledgeBase`` port over markdown files, with no external service."""

    def __init__(
        self,
        documents_dir: str | Path | None = None,
        *,
        settings: Settings | None = None,
        max_chars: int = 1200,
    ) -> None:
        self._settings = settings if settings is not None else get_settings()
        self._documents_dir = (
            Path(documents_dir)
            if documents_dir is not None
            else Path(self._settings.business_config_dir) / KNOWLEDGE_SUBDIR
        )
        self._max_chars = max_chars
        self._chunks = _load_documents(self._documents_dir, max_chars=max_chars)
        self._index: list[dict[str, float]] = _tfidf_vectors(self._chunks)
        self._vectors: list[list[float]] | None = None

    @property
    def snippets(self) -> list[Snippet]:
        """The document catalogue (no query, no relevance score)."""
        return [
            Snippet(id=chunk.id, text=chunk.text, source=chunk.source) for chunk in self._chunks
        ]

    @property
    def uses_embeddings(self) -> bool:
        """Whether ``search`` embeds with OpenAI instead of the offline retriever."""
        return self._settings.llm_api_key is not None

    @property
    def embedding_model(self) -> str:
        """Human-readable name of the active retriever, for logs and ``/health``."""
        return "openai" if self.uses_embeddings else "tfidf-fallback"

    async def search(self, query: str, k: int = 4) -> list[Snippet]:
        """Return the ``k`` chunks most relevant to ``query``, best first."""
        if k <= 0 or not self._chunks or not query.strip():
            return []
        if self.uses_embeddings:
            scores = await self._embedding_scores(query)
        else:
            scores = _cosine_scores(self._index, _tfidf_query(query, self._index))
        ranked = sorted(
            ((score, index) for index, score in enumerate(scores) if score > 0.0),
            key=lambda item: (-item[0], item[1]),
        )
        return [
            Snippet(
                id=self._chunks[index].id,
                text=self._chunks[index].text,
                source=self._chunks[index].source,
                score=round(score, 6),
            )
            for score, index in ranked[:k]
        ]

    async def _embedding_scores(self, query: str) -> list[float]:
        from langchain_openai import OpenAIEmbeddings

        embeddings = OpenAIEmbeddings(
            model=EMBEDDING_MODEL,
            api_key=self._settings.llm_api_key,
            base_url=self._settings.llm_base_url,
        )
        if self._vectors is None:
            self._vectors = await embeddings.aembed_documents(
                [chunk.text for chunk in self._chunks]
            )
        query_vector = await embeddings.aembed_query(query)
        return [_cosine_dense(query_vector, vector) for vector in self._vectors]


def _load_documents(directory: Path, *, max_chars: int) -> list[_Chunk]:
    """Split every markdown file of ``directory`` into one chunk per heading."""
    if not directory.is_dir():
        return []
    chunks: list[_Chunk] = []
    used: set[str] = set()
    for path in sorted(directory.glob("*.md")):
        text = path.read_text(encoding="utf-8")
        for title, body in _sections(text):
            chunk_text = f"{title}\n\n{body}".strip()
            for part in _split_long(chunk_text, max_chars=max_chars):
                chunk_id = _unique_id(path.stem, title, used)
                chunks.append(_Chunk(id=chunk_id, text=part, source=path.name))
    return chunks


def _sections(text: str) -> list[tuple[str, str]]:
    """Split markdown into ``(heading title, section body)`` pairs."""
    matches = list(_HEADING.finditer(text))
    if not matches:
        body = text.strip()
        return [("", body)] if body else []
    sections: list[tuple[str, str]] = []
    for index, match in enumerate(matches):
        start = match.end()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        body = text[start:end].strip()
        if body:
            sections.append((match.group("title").strip(), body))
    return sections


def _split_long(text: str, *, max_chars: int) -> list[str]:
    """Split a long section on paragraph boundaries so chunks stay prompt-sized."""
    if len(text) <= max_chars:
        return [text]
    parts: list[str] = []
    current = ""
    for paragraph in text.split("\n\n"):
        candidate = f"{current}\n\n{paragraph}".strip() if current else paragraph
        if len(candidate) > max_chars and current:
            parts.append(current)
            current = paragraph
        else:
            current = candidate
    if current:
        parts.append(current)
    return parts


def _unique_id(stem: str, title: str, used: set[str]) -> str:
    slug = "-".join(token for token in _WORD.split(_fold(title)) if token) or "section"
    candidate = f"{stem}#{slug}"
    sequence = 2
    while candidate in used:
        candidate = f"{stem}#{slug}-{sequence}"
        sequence += 1
    used.add(candidate)
    return candidate


def _fold(text: str) -> str:
    """Lowercase and strip accents so "garantía" matches "garantia"."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def _tokens(text: str) -> list[str]:
    return [
        token for token in _WORD.split(_fold(text)) if len(token) > 2 and token not in STOPWORDS
    ]


def _tfidf_vectors(chunks: list[_Chunk]) -> list[dict[str, float]]:
    """TF-IDF weight vector per chunk (term frequency normalised by length)."""
    counts = [Counter(_tokens(chunk.text)) for chunk in chunks]
    document_frequency: Counter[str] = Counter()
    for counter in counts:
        document_frequency.update(counter.keys())
    total = len(chunks)
    vectors: list[dict[str, float]] = []
    for counter in counts:
        size = sum(counter.values()) or 1
        vectors.append(
            {
                term: (count / size) * (math.log((total + 1) / (document_frequency[term] + 1)) + 1)
                for term, count in counter.items()
            }
        )
    return vectors


def _tfidf_query(query: str, index: list[dict[str, float]]) -> dict[str, float]:
    """Weight the query with the document frequencies of the corpus."""
    tokens = _tokens(query)
    if not tokens:
        return {}
    document_frequency: Counter[str] = Counter()
    for vector in index:
        document_frequency.update(vector.keys())
    total = len(index) or 1
    counter = Counter(tokens)
    size = sum(counter.values()) or 1
    return {
        term: (count / size) * (math.log((total + 1) / (document_frequency[term] + 1)) + 1)
        for term, count in counter.items()
    }


def _cosine_scores(index: list[dict[str, float]], query: dict[str, float]) -> list[float]:
    if not query:
        return [0.0 for _ in index]
    return [_cosine_sparse(query, vector) for vector in index]


def _cosine_sparse(first: dict[str, float], second: dict[str, float]) -> float:
    """Cosine similarity of two sparse term-weight vectors."""
    terms = set(first) & set(second)
    dot = sum(first[term] * second[term] for term in terms)
    first_norm = math.sqrt(sum(value * value for value in first.values()))
    second_norm = math.sqrt(sum(value * value for value in second.values()))
    if first_norm == 0 or second_norm == 0:
        return 0.0
    return dot / (first_norm * second_norm)


def _cosine_dense(first: list[float], second: list[float]) -> float:
    """Cosine similarity of two embedding vectors."""
    dot = sum(a * b for a, b in zip(first, second, strict=False))
    first_norm = math.sqrt(sum(value * value for value in first))
    second_norm = math.sqrt(sum(value * value for value in second))
    if first_norm == 0 or second_norm == 0:
        return 0.0
    return dot / (first_norm * second_norm)


__all__ = ["EMBEDDING_MODEL", "KNOWLEDGE_SUBDIR", "STOPWORDS", "InMemoryKnowledgeBase"]
