"""Tests for ``python -m agent_kit.adapters.kb <directory>`` (the setup-skill check).

The command prints the load report so a non-technical user can drop files into
``config/knowledge`` and confirm they were read.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from tests.unit.adapters.test_kb_formats import build_corpus

from agent_kit.adapters.kb.__main__ import main

MODULE = "agent_kit.adapters.kb"


def run_module(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", MODULE, *args],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def test_cli_reports_loaded_and_skipped_files(tmp_path: Path) -> None:
    corpus = build_corpus(tmp_path / "knowledge")

    result = run_module(str(corpus))

    assert result.returncode == 0, result.stderr
    assert f"knowledge directory: {corpus}" in result.stdout
    assert "loaded 9 files" in result.stdout
    assert "garantia.md: 2 documents, 2 chunks" in result.stdout
    assert "precios.xlsx: 2 documents, 2 chunks" in result.stdout
    assert "skipped 2 files" in result.stdout
    assert "logo.xyz: unsupported extension" in result.stdout
    assert "roto.pdf: cannot read PDF" in result.stdout


def test_cli_reports_an_empty_directory(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()

    result = run_module(str(empty))

    assert result.returncode == 0
    assert "no documents loaded" in result.stdout


def test_cli_rejects_a_missing_directory(tmp_path: Path) -> None:
    result = run_module(str(tmp_path / "nope"))

    assert result.returncode == 2
    assert "not a directory" in result.stderr
    assert result.stdout == ""


def test_cli_requires_exactly_one_argument() -> None:
    result = run_module()

    assert result.returncode == 2
    assert "usage" in result.stderr.lower()


def test_main_returns_two_for_missing_arguments(capsys: object) -> None:
    assert main([]) == 2


def test_main_accepts_a_directory(tmp_path: Path, capsys: object) -> None:
    corpus = build_corpus(tmp_path / "knowledge")

    assert main([str(corpus)]) == 0
    captured = capsys.readouterr()  # type: ignore[attr-defined]
    assert "loaded 9 files" in captured.out
