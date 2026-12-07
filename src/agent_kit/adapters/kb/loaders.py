"""Document loaders: turn one file of any supported format into ``RawDocument`` items.

The knowledge base is a folder of business documents, and a business folder is not
only markdown: manuals arrive as PDF, procedures as Word, price lists as Excel or CSV,
and a small integration often exports JSON. Each loader here normalises one format to
plain text with a heading (``title``) and a provenance detail (``section``), so the
rest of the adapter — chunking, ids, retrieval — stays format agnostic.

Two rules keep a real folder usable:

* a corrupt or unsupported file raises :class:`LoaderError` instead of leaking a
  library-specific exception, and the caller logs it, skips the file and keeps the rest
  of the corpus;
* numbers are rendered as the text the file already contains (``1999.99`` stays
  ``1999.99``), because a price the agent quotes must not drift.

Tabular formats (``.xlsx``, ``.xlsm``, ``.csv``, ``.tsv``) share one row-to-text rule:
the first row is the header, and every following row becomes a line
``column: value; column: value``. At most :data:`MAX_ROWS` rows per sheet (or file) are
kept; the rest is dropped with a warning instead of flooding the retrieval index.

A caller that needs the rows themselves instead of their prose form (the spreadsheet
ERP adapter) reads them through :func:`read_table`, which returns a :class:`Table` with
the same header and the same number text.
"""

from __future__ import annotations

import csv
import io
import json
import logging
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_HEADING = re.compile(r"^(#{1,6})[ \t]+(?P<title>.+?)[ \t]*#*[ \t]*$", re.MULTILINE)

#: File extensions the knowledge base can read (lowercase, with the leading dot).
SUPPORTED_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".md",
        ".txt",
        ".pdf",
        ".docx",
        ".xlsx",
        ".xlsm",
        ".csv",
        ".tsv",
        ".json",
        ".jsonl",
    }
)

#: Chunks of a plain-text file never exceed this many characters.
MAX_CHARS = 1200

#: Rows read per sheet (``.xlsx``/``.xlsm``) or per file (``.csv``/``.tsv``).
MAX_ROWS = 500

#: Word styles treated as section boundaries in a ``.docx``.
HEADING_STYLES: frozenset[str] = frozenset({"heading 1", "heading 2", "heading 3"})

#: Keys used to title a JSON object, in order of preference.
TITLE_KEYS: tuple[str, ...] = (
    "nombre",
    "name",
    "titulo",
    "título",
    "title",
    "producto",
    "product",
    "servicio",
    "service",
    "plan",
    "pregunta",
    "question",
)

_BLANK_LINES = re.compile(r"\n\s*\n")


class LoaderError(Exception):
    """A file cannot be read as its extension promises (corrupt or unsupported)."""


@dataclass(frozen=True, slots=True)
class Table:
    """The rows of one tabular file (or one workbook sheet), already rendered as text.

    The first row of the source is the header; ``rows`` keeps every following row padded
    to the header width, so ``records`` can zip them without guessing. Blank rows are
    dropped and cells keep the text the file spells (``1999.99`` stays ``1999.99``).
    """

    header: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...] = ()

    @classmethod
    def from_rows(cls, rows: Iterable[Sequence[Any]]) -> Table:
        """Build a table from raw rows (cells of any type), the first one being the header."""
        rendered = [[cell_text(cell) for cell in row] for row in rows]
        if not rendered:
            return cls(header=())
        header = tuple(rendered[0])
        width = len(header)
        body: list[tuple[str, ...]] = []
        for row in rendered[1:]:
            cells = tuple(row[:width]) + ("",) * max(0, width - len(row))
            if not any(cells):
                continue
            body.append(cells)
        return cls(header=header, rows=tuple(body))

    def normalized_header(self) -> tuple[str, ...]:
        """The header lowercased and stripped, the way the ERP layout names its columns."""
        return tuple(cell.strip().casefold() for cell in self.header)

    def records(self) -> list[dict[str, str]]:
        """One mapping per row, keyed by the normalised column name."""
        columns = self.normalized_header()
        return [dict(zip(columns, row, strict=False)) for row in self.rows]


@dataclass(frozen=True, slots=True)
class RawDocument:
    """One unit of text extracted from a file, before chunking.

    ``title`` is the heading printed above the text (empty when the format has no
    headings); ``section`` is the provenance detail — the markdown heading, the PDF
    page, the spreadsheet sheet, the JSONL line — and ``source`` the file name.
    """

    title: str
    text: str
    source: str
    section: str | None = None


def extract_documents(path: Path) -> list[RawDocument]:
    """Read ``path`` and return its documents, or raise :class:`LoaderError`.

    Empty documents are dropped so no format contributes blank chunks.
    """
    loader = _LOADERS.get(path.suffix.casefold())
    if loader is None:
        raise LoaderError("unsupported extension")
    return [document for document in loader(path) if document.text.strip()]


# --------------------------------------------------------------------------- markdown


def _load_markdown(path: Path) -> list[RawDocument]:
    """One document per ATX heading, as the original markdown-only adapter did."""
    source = path.name
    return [
        RawDocument(title=heading, text=body, source=source, section=heading or None)
        for heading, body in _sections(decode_text(path))
    ]


def _load_text(path: Path) -> list[RawDocument]:
    """Plain text: one document per blank-line separated paragraph, capped in size."""
    return [
        RawDocument(title="", text=chunk, source=path.name)
        for chunk in paragraph_chunks(decode_text(path))
    ]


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


def paragraph_chunks(text: str, *, max_chars: int = MAX_CHARS) -> list[str]:
    """Split plain text on blank lines and hard-wrap paragraphs longer than ``max_chars``."""
    chunks: list[str] = []
    for paragraph in _BLANK_LINES.split(text.strip()):
        piece = paragraph.strip()
        while len(piece) > max_chars:
            chunks.append(piece[:max_chars])
            piece = piece[max_chars:].strip()
        if piece:
            chunks.append(piece)
    return chunks


# -------------------------------------------------------------------------------- pdf


def _load_pdf(path: Path) -> list[RawDocument]:
    """One document per page; a page without text is a scanned page and is skipped."""
    from pypdf import PdfReader

    try:
        reader = PdfReader(str(path))
        if reader.is_encrypted:
            reader.decrypt("")
        pages = list(reader.pages)
    except Exception as error:
        raise LoaderError(f"cannot read PDF: {error}") from error
    if not pages:
        raise LoaderError("cannot read PDF: no pages")

    documents: list[RawDocument] = []
    for number, page in enumerate(pages, start=1):
        try:
            text = (page.extract_text() or "").strip()
        except Exception as error:
            raise LoaderError(f"cannot read PDF page {number}: {error}") from error
        if not text:
            logger.warning(
                "knowledge: %s page %d has no text (scanned?), skipping it", path.name, number
            )
            continue
        title = first_line(text) or path.name
        documents.append(
            RawDocument(
                title=title,
                text=_without_first_line(text, title),
                source=path.name,
                section=f"page {number}",
            )
        )
    return documents


def _without_first_line(text: str, title: str) -> str:
    """Drop the line used as the heading so the chunk does not repeat it."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != title:
        return text
    remainder = "\n".join(lines[1:]).strip()
    return remainder or text


# ------------------------------------------------------------------------------- docx


def _load_docx(path: Path) -> list[RawDocument]:
    """One document per Heading 1/2/3 section; tables become Markdown tables."""
    from docx import Document
    from docx.oxml.ns import qn
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    try:
        document = Document(str(path))
    except Exception as error:
        raise LoaderError(f"cannot read DOCX: {error}") from error

    documents: list[RawDocument] = []
    heading: str | None = None
    blocks: list[str] = []

    def flush() -> None:
        text = "\n\n".join(blocks).strip()
        if text:
            documents.append(
                RawDocument(
                    title=heading or path.stem,
                    text=text,
                    source=path.name,
                    section=heading,
                )
            )
        blocks.clear()

    # Iterate the body in order so a table stays in the section it appears in.
    for child in document.element.body.iterchildren():
        if child.tag == qn("w:p"):
            paragraph = Paragraph(child, document)
            if _is_heading(paragraph):
                flush()
                heading = paragraph.text.strip()
                continue
            text = paragraph.text.strip()
            if text:
                blocks.append(text)
        elif child.tag == qn("w:tbl"):
            blocks.append(_table_as_markdown(Table(child, document)))
    flush()
    return documents


def _is_heading(paragraph: Any) -> bool:
    """Whether the paragraph uses a Heading 1/2/3 style (localised or not)."""
    style = paragraph.style
    name = (getattr(style, "name", "") or "").strip().casefold()
    style_id = (getattr(style, "style_id", "") or "").strip().casefold()
    return name in HEADING_STYLES or style_id in HEADING_STYLES or style_id.startswith("heading")


def _table_as_markdown(table: Any) -> str:
    """Render a docx table as a Markdown table (first row is the header)."""
    rows = [[cell_text(cell.text) for cell in row.cells] for row in table.rows]
    if not rows:
        return ""
    header = rows[0]
    lines = ["| " + " | ".join(header) + " |", "| " + " | ".join("---" for _ in header) + " |"]
    for row in rows[1:]:
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)


# ------------------------------------------------------------------ tabular formats


def open_workbook(path: Path) -> Any:
    """Open a workbook read-only and value-only, or raise :class:`LoaderError`.

    ``openpyxl`` is imported here so a deployment that never reads a workbook does not
    pay for it, and an ``.xlsx`` that is really a zip of something else fails as a
    :class:`LoaderError` instead of a library exception.
    """
    from openpyxl import load_workbook  # type: ignore[import-untyped]

    try:
        return load_workbook(path, read_only=True, data_only=True)
    except Exception as error:
        raise LoaderError(f"cannot read workbook: {error}") from error


def _load_xlsx(path: Path) -> list[RawDocument]:
    """One document per sheet, each row rendered as ``column: value`` lines."""
    workbook = open_workbook(path)
    try:
        documents: list[RawDocument] = []
        for sheet in workbook.worksheets:
            lines = _rows_as_lines(
                sheet.iter_rows(values_only=True), label=f"sheet {sheet.title!r}"
            )
            if lines:
                documents.append(
                    RawDocument(
                        title=path.stem,
                        text="\n".join(lines),
                        source=path.name,
                        section=sheet.title,
                    )
                )
        return documents
    finally:
        workbook.close()


def _load_csv(path: Path) -> list[RawDocument]:
    """One document per delimited file, sniffing the delimiter and the encoding."""
    text = decode_text(path)
    delimiter = _sniff_delimiter(text, path.suffix.casefold())
    try:
        rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    except csv.Error as error:
        raise LoaderError(f"cannot read delimited file: {error}") from error
    lines = _rows_as_lines(rows, label=f"file {path.name!r}")
    if not lines:
        return []
    return [RawDocument(title=path.stem, text="\n".join(lines), source=path.name, section=None)]


def _sniff_delimiter(text: str, suffix: str) -> str:
    """Detect the column separator, defaulting to a comma when the sample is unclear."""
    if suffix == ".tsv":
        return "\t"
    try:
        return csv.Sniffer().sniff(text[:2048], delimiters=",;\t|").delimiter
    except csv.Error:
        return ","


def _rows_as_lines(rows: Iterable[Sequence[Any]], *, label: str) -> list[str]:
    """Render rows as ``column: value; …`` lines, keeping the header as column names."""
    iterator = iter(rows)
    header = next(iterator, None)
    if header is None:
        return []
    columns = [cell_text(value) or f"column {index + 1}" for index, value in enumerate(header)]
    lines: list[str] = []
    for row in iterator:
        pairs: list[str] = []
        for index, cell in enumerate(row):
            value = cell_text(cell)
            if not value:
                continue
            column = columns[index] if index < len(columns) else f"column {index + 1}"
            pairs.append(f"{column}: {value}")
        if not pairs:
            continue
        if len(lines) == MAX_ROWS:
            logger.warning(
                "knowledge: %s has more than %d rows, truncating the rest", label, MAX_ROWS
            )
            break
        lines.append("; ".join(pairs))
    return lines


#: Extensions :func:`read_table` reads as a delimited file (single table).
DELIMITED_EXTENSIONS: frozenset[str] = frozenset({".csv", ".tsv"})

#: Extensions :func:`read_table` reads as a workbook (one table per sheet).
WORKBOOK_EXTENSIONS: frozenset[str] = frozenset({".xlsx", ".xlsm"})


def read_table(path: Path, *, sheet: str | None = None) -> Table:
    """Read one delimited file, or one sheet of a workbook, as a :class:`Table`.

    Args:
        path: file to read.
        sheet: sheet to read in a workbook; delimited files have no sheets and reject it.

    Raises:
        LoaderError: when the file is missing, its format is not tabular, or it is corrupt.
        LookupError: when the workbook has no sheet called ``sheet``.
    """
    suffix = path.suffix.casefold()
    if not path.is_file():
        raise LoaderError(f"file not found: {path}")
    if suffix in DELIMITED_EXTENSIONS:
        if sheet is not None:
            raise LoaderError(f"{path.name} is not a workbook, it has no {sheet!r} sheet")
        return _delimited_table(path)
    if suffix in WORKBOOK_EXTENSIONS:
        return _workbook_table(path, sheet)
    formats = _supported(DELIMITED_EXTENSIONS | WORKBOOK_EXTENSIONS)
    raise LoaderError(f"unsupported table format: {path.name} (use {formats})")


def _delimited_table(path: Path) -> Table:
    """One delimited file as a table (sniffed delimiter, exact cell text)."""
    text = decode_text(path)
    delimiter = _sniff_delimiter(text, path.suffix.casefold())
    try:
        rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    except csv.Error as error:
        raise LoaderError(f"cannot read delimited file: {error}") from error
    return Table.from_rows(rows)


def _workbook_table(path: Path, sheet: str | None) -> Table:
    """One sheet of a workbook as a table; the sheet name is matched case-insensitively."""
    workbook = open_workbook(path)
    try:
        names = list(workbook.sheetnames)
        if sheet is None:
            if not names:
                raise LookupError(f"{path.name} has no sheets")
            chosen = names[0]
        else:
            wanted = sheet.strip().casefold()
            matches = [title for title in names if title.strip().casefold() == wanted]
            if not matches:
                raise LookupError(
                    f"{path.name} has no {sheet!r} sheet; found {', '.join(names) or 'none'}"
                )
            chosen = matches[0]
        worksheet = workbook[chosen]
        return Table.from_rows(worksheet.iter_rows(values_only=True))
    finally:
        workbook.close()


def _supported(extensions: Iterable[str]) -> str:
    """Render a set of extensions for an error message."""
    return ", ".join(sorted(extensions))


# ------------------------------------------------------------------------------- json


def _load_json(path: Path) -> list[RawDocument]:
    """A list of objects becomes one document per object; a dict is a single document."""
    try:
        payload = json.loads(decode_text(path))
    except json.JSONDecodeError as error:
        raise LoaderError(f"cannot read JSON: {error}") from error
    if isinstance(payload, dict):
        return [_object_document(path, payload)]
    if isinstance(payload, list):
        return [_object_document(path, item, index=index) for index, item in enumerate(payload, 1)]
    return [RawDocument(title=path.stem, text=cell_text(payload), source=path.name)]


def _load_jsonl(path: Path) -> list[RawDocument]:
    """One document per non-blank JSON line, with its line number as the section."""
    documents: list[RawDocument] = []
    for number, raw in enumerate(decode_text(path).splitlines(), start=1):
        if not raw.strip():
            continue
        try:
            item = json.loads(raw)
        except json.JSONDecodeError as error:
            raise LoaderError(f"cannot read JSON line {number}: {error}") from error
        documents.append(_object_document(path, item, index=number, section=f"line {number}"))
    return documents


def _object_document(
    path: Path, item: Any, *, index: int | None = None, section: str | None = None
) -> RawDocument:
    """Flatten one JSON value into dotted ``key: value`` lines."""
    if isinstance(item, dict):
        title = _object_title(item) or (f"{path.stem} #{index}" if index else path.stem)
        text = "\n".join(_flatten(item))
    else:
        title = f"{path.stem} #{index}" if index else path.stem
        text = cell_text(item)
    return RawDocument(title=title, text=text, source=path.name, section=section)


def _object_title(mapping: dict[str, Any]) -> str:
    """First recognised descriptive key of a JSON object, as its title."""
    for key in TITLE_KEYS:
        value = mapping.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _flatten(mapping: dict[str, Any], prefix: str = "") -> list[str]:
    """Render a JSON object as ``key: value`` lines, spelling nested paths with dots."""
    lines: list[str] = []
    for key, value in mapping.items():
        label = f"{prefix}{key}"
        if isinstance(value, dict):
            lines.extend(_flatten(value, prefix=f"{label}."))
        elif isinstance(value, (list, tuple)):
            lines.extend(_flatten_sequence(value, label))
        else:
            text = cell_text(value)
            if text:
                lines.append(f"{label}: {text}")
    return lines


def _flatten_sequence(values: Sequence[Any], label: str) -> list[str]:
    """Flatten a JSON array under ``label.0``, ``label.1``, …"""
    lines: list[str] = []
    for index, item in enumerate(values):
        item_label = f"{label}.{index}"
        if isinstance(item, dict):
            lines.extend(_flatten(item, prefix=f"{item_label}."))
        elif isinstance(item, (list, tuple)):
            lines.extend(_flatten_sequence(item, item_label))
        else:
            text = cell_text(item)
            if text:
                lines.append(f"{item_label}: {text}")
    return lines


# ----------------------------------------------------------------------------- shared


def decode_text(path: Path) -> str:
    """Read a text file as UTF-8, falling back to Latin-1 (old Spanish exports)."""
    data = path.read_bytes()
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def cell_text(value: Any) -> str:
    """Render a scalar the way the source file spells it (prices keep every digit)."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else repr(value)
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return format(value, "f")
    return str(value).strip()


def first_line(text: str) -> str:
    """First non-empty stripped line of ``text``, or an empty string."""
    for line in text.splitlines():
        if line.strip():
            return line.strip()
    return ""


#: Loader per extension; unknown extensions are rejected before reaching this table.
_LOADERS: dict[str, Callable[[Path], list[RawDocument]]] = {
    ".md": _load_markdown,
    ".txt": _load_text,
    ".pdf": _load_pdf,
    ".docx": _load_docx,
    ".xlsx": _load_xlsx,
    ".xlsm": _load_xlsx,
    ".csv": _load_csv,
    ".tsv": _load_csv,
    ".json": _load_json,
    ".jsonl": _load_jsonl,
}


__all__ = [
    "DELIMITED_EXTENSIONS",
    "HEADING_STYLES",
    "MAX_CHARS",
    "MAX_ROWS",
    "SUPPORTED_EXTENSIONS",
    "TITLE_KEYS",
    "WORKBOOK_EXTENSIONS",
    "LoaderError",
    "RawDocument",
    "Table",
    "cell_text",
    "decode_text",
    "extract_documents",
    "first_line",
    "open_workbook",
    "paragraph_chunks",
    "read_table",
]
