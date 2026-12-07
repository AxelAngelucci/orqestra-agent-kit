"""In-memory knowledge base: documents of every supported format, offline retrieval.

The adapter loads the business documents of a directory (``config/knowledge`` in the
boilerplate) through :mod:`agent_kit.adapters.kb.loaders` — markdown, plain text, PDF,
Word, Excel, CSV/TSV, JSON and JSONL — splits each document into one chunk per section
(heading, page, sheet, record) and answers ``search`` with the most relevant chunks. A
corrupt or unsupported file is skipped and reported instead of breaking the corpus.

Two retrievers, one interface:

* when ``Settings.llm_api_key`` is set the chunks are embedded with
  ``langchain_openai.OpenAIEmbeddings`` and queries are matched by cosine
  similarity (dense retrieval, best recall on paraphrases);
* otherwise a deterministic TF-IDF cosine over accent-folded tokens is used, so the
  boilerplate, the test suite and an air-gapped demo work without an API key.

The Spanish business documents are the content; the code is English.
"""

from __future__ import annotations

import logging
import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from agent_kit.adapters.kb.loaders import (
    MAX_CHARS,
    SUPPORTED_EXTENSIONS,
    LoaderError,
    RawDocument,
    extract_documents,
)
from agent_kit.config import Settings, get_settings
from agent_kit.domain.knowledge import Snippet

logger = logging.getLogger(__name__)

#: Subdirectory of ``Settings.business_config_dir`` holding the business documents.
KNOWLEDGE_SUBDIR = "knowledge"

#: Embedding model used when ``Settings.llm_api_key`` is set.
EMBEDDING_MODEL = "text-embedding-3-small"

#: Chunk size used unless the caller asks for another one.
DEFAULT_MAX_CHARS = MAX_CHARS

#: A README in the corpus folder explains the folder; it is not business knowledge.
FOLDER_README = "readme.md"
FOLDER_README_REASON = "folder README, not business knowledge"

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
    """One section of one document."""

    id: str
    text: str
    source: str


@dataclass(frozen=True, slots=True)
class LoadedFile:
    """One file that contributed documents, with how many chunks it produced."""

    source: str
    documents: int
    chunks: int


@dataclass(frozen=True, slots=True)
class SkippedFile:
    """One file that was not loaded, and the reason the user can act on."""

    source: str
    reason: str


@dataclass(frozen=True, slots=True)
class LoadReport:
    """What the knowledge base read and what it left out, in directory order."""

    loaded: tuple[LoadedFile, ...] = ()
    skipped: tuple[SkippedFile, ...] = ()

    @property
    def chunks(self) -> int:
        """Total chunks contributed by the loaded files."""
        return sum(entry.chunks for entry in self.loaded)

    def lines(self) -> list[str]:
        """The report as printable lines (used by the CLI and the docs)."""
        if self.loaded:
            lines = [f"loaded {_plural(len(self.loaded), 'file')}, {self.chunks} chunks"]
            lines += [
                f"  {entry.source}: {_plural(entry.documents, 'document')}, "
                f"{_plural(entry.chunks, 'chunk')}"
                for entry in self.loaded
            ]
        else:
            lines = ["no documents loaded"]
        if self.skipped:
            lines.append(f"skipped {_plural(len(self.skipped), 'file')}")
            lines += [f"  {entry.source}: {entry.reason}" for entry in self.skipped]
        return lines

    def describe(self) -> str:
        """The printable report as a single string."""
        return "\n".join(self.lines())


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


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
        self._chunks, self._report = load_documents_dir(self._documents_dir, max_chars=max_chars)
        self._index: list[dict[str, float]] = _tfidf_vectors(self._chunks)
        self._vectors: list[list[float]] | None = None

    def load_report(self) -> LoadReport:
        """Which files were loaded (with chunk counts) and which were skipped, and why."""
        return self._report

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


def load_documents_dir(
    directory: Path, *, max_chars: int = DEFAULT_MAX_CHARS
) -> tuple[list[_Chunk], LoadReport]:
    """Read every supported file under ``directory`` into chunks, recursing into folders.

    One unreadable file never sinks the corpus: it is logged once, recorded in the
    report and the walk continues with the next file.
    """
    if not directory.is_dir():
        return [], LoadReport()
    chunks: list[_Chunk] = []
    used: set[str] = set()
    loaded: list[LoadedFile] = []
    skipped: list[SkippedFile] = []
    for path in sorted(candidate for candidate in directory.rglob("*") if candidate.is_file()):
        source = path.relative_to(directory).as_posix()
        if path.name.casefold() == FOLDER_README:
            skipped.append(SkippedFile(source=source, reason=FOLDER_README_REASON))
            continue
        try:
            documents = extract_documents(path)
        except LoaderError as error:
            skipped.append(SkippedFile(source=source, reason=str(error)))
            logger.info("knowledge: skipping %s: %s", source, error)
            continue
        except Exception as error:
            reason = f"{type(error).__name__}: {error}"
            skipped.append(SkippedFile(source=source, reason=reason))
            logger.info("knowledge: skipping %s: %s", source, reason)
            continue
        file_chunks = _chunks_for(path, documents, used=used, max_chars=max_chars)
        chunks.extend(file_chunks)
        loaded.append(LoadedFile(source=source, documents=len(documents), chunks=len(file_chunks)))
    return chunks, LoadReport(loaded=tuple(loaded), skipped=tuple(skipped))


def _chunks_for(
    path: Path, documents: list[RawDocument], *, used: set[str], max_chars: int
) -> list[_Chunk]:
    """Split the documents of one file into sized chunks with stable unique ids."""
    chunks: list[_Chunk] = []
    for document in documents:
        heading = document.title.strip()
        text = f"{heading}\n\n{document.text}".strip() if heading else document.text.strip()
        for part in _split_long(text, max_chars=max_chars):
            chunks.append(
                _Chunk(
                    id=_unique_id(path.stem, heading, used),
                    text=part,
                    source=document.source,
                )
            )
    return chunks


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


__all__ = [
    "DEFAULT_MAX_CHARS",
    "EMBEDDING_MODEL",
    "KNOWLEDGE_SUBDIR",
    "STOPWORDS",
    "SUPPORTED_EXTENSIONS",
    "InMemoryKnowledgeBase",
    "LoadReport",
    "LoadedFile",
    "SkippedFile",
    "load_documents_dir",
]
