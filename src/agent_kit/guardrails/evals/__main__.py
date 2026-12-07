"""``python -m agent_kit.guardrails.evals [config/evals]``: run the evaluation cases.

Prints one line per case (``PASS``/``FAIL`` with the unmet expectation) and exits ``0``
when everything passed, ``1`` when a case failed, ``2`` on a usage or load error. It is
the command a CI job (``make evals``) and a person before a release run.
"""

from __future__ import annotations

import asyncio
import logging
import sys
from collections.abc import Sequence
from pathlib import Path

from agent_kit.guardrails.evals.cases import load_cases
from agent_kit.guardrails.evals.harness import DEFAULT_BUSINESS_CONFIG
from agent_kit.guardrails.evals.runner import DEFAULT_CASES, run_cases

USAGE = "usage: python -m agent_kit.guardrails.evals [cases-directory]"


def main(argv: Sequence[str] | None = None) -> int:
    """Run the cases of ``argv[0]`` (``config/evals`` by default) and print the report."""
    arguments = list(sys.argv[1:] if argv is None else argv)
    if len(arguments) > 1:
        print(USAGE, file=sys.stderr)
        return 2
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    # The in-memory checkpointer warns once per domain class it deserializes; a case run
    # is not the place to read that noise, and nothing in the report depends on it.
    logging.getLogger("langgraph.checkpoint.serde.jsonplus").setLevel(logging.ERROR)

    directory = Path(arguments[0]) if arguments else DEFAULT_CASES
    try:
        cases = load_cases(directory)
    except (OSError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2

    business_config = directory.parent if directory.is_dir() else DEFAULT_BUSINESS_CONFIG
    report = asyncio.run(run_cases(cases, business_config_dir=business_config))
    print(report.render())
    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
