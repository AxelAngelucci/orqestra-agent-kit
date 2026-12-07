"""Knowledge base adapters.

``loaders`` turns one file of any supported format into ``RawDocument`` items;
``inmemory`` chunks them and answers ``search`` with or without embeddings, and
``python -m agent_kit.adapters.kb <directory>`` prints what a folder contributed.
"""

from __future__ import annotations

from agent_kit.adapters.kb.inmemory import (
    InMemoryKnowledgeBase,
    LoadedFile,
    LoadReport,
    SkippedFile,
    load_documents_dir,
)
from agent_kit.adapters.kb.loaders import (
    SUPPORTED_EXTENSIONS,
    LoaderError,
    RawDocument,
    extract_documents,
)

__all__ = [
    "SUPPORTED_EXTENSIONS",
    "InMemoryKnowledgeBase",
    "LoadReport",
    "LoadedFile",
    "LoaderError",
    "RawDocument",
    "SkippedFile",
    "extract_documents",
    "load_documents_dir",
]
