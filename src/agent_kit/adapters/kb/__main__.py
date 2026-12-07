"""``python -m agent_kit.adapters.kb <directory>``: print the knowledge-base load report.

The guided setup skill runs this after the user drops documents into
``config/knowledge``: it lists every file that was read (with its document and chunk
counts) and every file that was skipped (with the reason), so a non-technical owner can
confirm the agent will actually find the content.
"""

from __future__ import annotations

import logging
import sys
from collections.abc import Sequence
from pathlib import Path

from agent_kit.adapters.kb.inmemory import InMemoryKnowledgeBase

USAGE = "usage: python -m agent_kit.adapters.kb <knowledge-directory>"


def main(argv: Sequence[str] | None = None) -> int:
    """Print the load report of ``argv[0]``; return the process exit code."""
    arguments = list(sys.argv[1:] if argv is None else argv)
    if len(arguments) != 1:
        print(USAGE, file=sys.stderr)
        return 2
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")

    directory = Path(arguments[0])
    if not directory.is_dir():
        print(f"error: {directory} is not a directory", file=sys.stderr)
        print(USAGE, file=sys.stderr)
        return 2

    report = InMemoryKnowledgeBase(directory).load_report()
    print(f"knowledge directory: {directory}")
    print(report.describe())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
