"""Tests for the knowledge-base document loaders (one loader per format).

The corpus is generated at test time with the real libraries (``pypdf``,
``python-docx``, ``openpyxl``) instead of committing binary fixtures, so the tests
stay readable and the repository carries no generated blobs. The builders below are
reused by ``test_kb_formats.py``, which loads the same corpus through
``InMemoryKnowledgeBase``.
"""

from __future__ import annotations

import dataclasses
import json
import logging
from pathlib import Path

import pytest

from agent_kit.adapters.kb.loaders import (
    SUPPORTED_EXTENSIONS,
    LoaderError,
    RawDocument,
    extract_documents,
)

XLSX_PRICE = "1999.99"


# --------------------------------------------------------------------------- builders


def _pdf_bytes(pages: list[str]) -> bytes:
    """Build a minimal, valid PDF with one text page per entry (Helvetica, one Tj)."""
    objects: dict[int, bytes] = {}
    objects[3] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    kids: list[int] = []
    next_id = 4
    for text in pages:
        page_id, content_id = next_id, next_id + 1
        next_id += 2
        escaped = (text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")).encode(
            "latin-1"
        )
        stream = b"BT /F1 12 Tf 14 TL 72 720 Td (" + escaped + b") Tj ET"
        objects[content_id] = b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream"
        objects[page_id] = (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 3 0 R >> >> /Contents %d 0 R >>" % content_id
        )
        kids.append(page_id)
    objects[2] = (
        b"<< /Type /Pages /Kids ["
        + b" ".join(b"%d 0 R" % kid for kid in kids)
        + b"] /Count %d >>" % len(kids)
    )
    objects[1] = b"<< /Type /Catalog /Pages 2 0 R >>"

    out = bytearray(b"%PDF-1.4\n")
    offsets: dict[int, int] = {}
    for ident in sorted(objects):
        offsets[ident] = len(out)
        out += b"%d 0 obj\n" % ident + objects[ident] + b"\nendobj\n"
    xref_offset = len(out)
    size = max(objects) + 1
    out += b"xref\n0 %d\n" % size
    out += b"0000000000 65535 f \n"
    for ident in range(1, size):
        out += b"%010d 00000 n \n" % offsets[ident]
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        size,
        xref_offset,
    )
    return bytes(out)


def write_pdf(path: Path, pages: list[str]) -> Path:
    """Write a text PDF to ``path`` (one page per entry)."""
    path.write_bytes(_pdf_bytes(pages))
    return path


def write_corrupt_pdf(path: Path) -> Path:
    """Write a file that claims to be a PDF but has no readable structure."""
    path.write_bytes(b"%PDF-1.4\nthis is not a pdf\n%%EOF\n")
    return path


def write_docx(path: Path) -> Path:
    """Write a docx with Heading 1/2 sections, a paragraph and a Markdown-able table."""
    from docx import Document

    document = Document()
    document.add_heading("Service oficial", level=1)
    document.add_paragraph("El service oficial atiende de lunes a viernes de 9 a 18.")
    document.add_heading("Repuestos", level=2)
    document.add_paragraph("Los repuestos originales tienen garantía de un año.")
    document.add_heading("Precios de referencia", level=3)
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Modelo"
    table.cell(0, 1).text = "Precio"
    table.cell(1, 0).text = "Corolla"
    table.cell(1, 1).text = XLSX_PRICE
    document.save(path)
    return path


def write_xlsx(path: Path, *, extra_rows: int = 0) -> Path:
    """Write a two-sheet workbook whose second sheet has a price column.

    ``extra_rows`` pads the first sheet past the row limit of the loader.
    """
    from openpyxl import Workbook

    workbook = Workbook()
    first = workbook.active
    assert first is not None
    first.title = "Catalogo"
    first.append(["modelo", "precio", "stock"])
    first.append(["Corolla", 1999.99, 3])
    first.append(["Etios", 1450.5, 0])
    for index in range(extra_rows):
        first.append([f"Modelo {index}", 100 + index, index])

    second = workbook.create_sheet("Planes")
    second.append(["plan", "cuotas", "detalle"])
    second.append(["clasico", 12, "anticipo del 20 %"])
    workbook.save(path)
    return path


def write_csv(path: Path) -> Path:
    """Write a latin-1, ``;``-delimited CSV with an accented header and a price."""
    path.write_bytes(
        "producto;precio;nota\nCorolla;1999.99;usado ñandú\nEtios;1450.5;\n".encode("latin-1")
    )
    return path


def write_json(path: Path) -> Path:
    """Write a JSON list of objects, one of them with nested dict/list values."""
    payload = [
        {"nombre": "Plan clásico", "precio": 1999.99, "detalle": {"cuotas": [12, 24]}},
        {"nombre": "Plan flexible", "precio": 2500.5, "activo": True},
    ]
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def write_jsonl(path: Path) -> Path:
    """Write two JSON lines."""
    lines = [
        {"pregunta": "¿Cuánto sale el service?", "respuesta": "Desde 80.000 pesos."},
        {"pregunta": "¿Aceptan tarjeta?", "respuesta": "Sí, hasta 12 cuotas."},
    ]
    path.write_text("\n".join(json.dumps(line, ensure_ascii=False) for line in lines) + "\n")
    return path


# ----------------------------------------------------------------------------- tests


def test_supported_extensions_cover_every_loader() -> None:
    assert {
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
    } == set(SUPPORTED_EXTENSIONS)


def test_extract_markdown_splits_on_headings(tmp_path: Path) -> None:
    path = tmp_path / "garantia.md"
    path.write_text(
        "# Garantía\n\nCubre 12 meses o 20.000 km.\n\n## Trámite\n\nAcercate con el DNI.\n",
        encoding="utf-8",
    )

    documents = extract_documents(path)

    assert [(doc.title, doc.section) for doc in documents] == [
        ("Garantía", "Garantía"),
        ("Trámite", "Trámite"),
    ]
    assert [doc.text for doc in documents] == [
        "Cubre 12 meses o 20.000 km.",
        "Acercate con el DNI.",
    ]
    assert {doc.source for doc in documents} == {"garantia.md"}


def test_extract_markdown_without_headings_keeps_the_whole_text(tmp_path: Path) -> None:
    path = tmp_path / "notas.md"
    path.write_text("Texto sin títulos.\n", encoding="utf-8")

    documents = extract_documents(path)

    assert [doc.title for doc in documents] == [""]
    assert [doc.text for doc in documents] == ["Texto sin títulos."]


def test_extract_text_splits_blank_lines_and_caps_chunk_size(tmp_path: Path) -> None:
    path = tmp_path / "notas.txt"
    paragraph = "x" * 800
    path.write_text(f"{paragraph}\n\nsegundo párrafo\n\n", encoding="utf-8")

    documents = extract_documents(path)

    assert [doc.text for doc in documents] == ["x" * 800, "segundo párrafo"]
    assert all(len(document.text) <= 1200 for document in documents)
    assert all(document.section is None for document in documents)


def test_extract_pdf_makes_one_section_per_page(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = write_pdf(
        tmp_path / "manual.pdf",
        ["Manual del Corolla\nAceite cada 10.000 km.\nsegunda linea", "", "Fin del manual."],
    )

    with caplog.at_level(logging.WARNING, logger="agent_kit.adapters.kb.loaders"):
        documents = extract_documents(path)

    assert [doc.section for doc in documents] == ["page 1", "page 3"]
    assert documents[0].title == "Manual del Corolla"
    assert "Aceite cada 10.000 km." in documents[0].text
    assert "scanned" in caplog.text.lower(), "a page without text must warn and be skipped"
    assert all(doc.source == "manual.pdf" for doc in documents)


def test_extract_pdf_without_text_uses_the_file_name(tmp_path: Path) -> None:
    path = write_pdf(tmp_path / "vacio.pdf", ["\n\n"])

    assert extract_documents(path) == []


def test_extract_corrupt_pdf_raises_a_loader_error(tmp_path: Path) -> None:
    path = write_corrupt_pdf(tmp_path / "roto.pdf")

    with pytest.raises(LoaderError):
        extract_documents(path)


def test_extract_docx_follows_headings_and_renders_tables_as_markdown(tmp_path: Path) -> None:
    documents = extract_documents(write_docx(tmp_path / "service.docx"))

    assert [doc.title for doc in documents] == [
        "Service oficial",
        "Repuestos",
        "Precios de referencia",
    ]
    assert all(doc.source == "service.docx" for doc in documents)
    assert documents[0].text == "El service oficial atiende de lunes a viernes de 9 a 18."
    assert "Los repuestos originales tienen garantía de un año." in documents[1].text
    table = documents[2].text
    assert "| Modelo | Precio |" in table
    assert "| --- | --- |" in table
    assert "| Corolla | 1999.99 |" in table


def test_extract_xlsx_makes_one_document_per_sheet_with_exact_numbers(tmp_path: Path) -> None:
    documents = extract_documents(write_xlsx(tmp_path / "precios.xlsx"))

    assert [(doc.title, doc.section) for doc in documents] == [
        ("precios", "Catalogo"),
        ("precios", "Planes"),
    ]
    catalogue = documents[0].text.splitlines()
    assert catalogue[0] == "modelo: Corolla; precio: 1999.99; stock: 3"
    assert catalogue[1] == "modelo: Etios; precio: 1450.5; stock: 0"
    assert "precio: 1999.99" in documents[0].text
    assert "1999.9900000000002" not in documents[0].text
    assert "plan: clasico; cuotas: 12; detalle: anticipo del 20 %" in documents[1].text


def test_extract_xlsx_warns_and_truncates_beyond_the_row_limit(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = write_xlsx(tmp_path / "grande.xlsx", extra_rows=510)

    with caplog.at_level(logging.WARNING, logger="agent_kit.adapters.kb.loaders"):
        documents = extract_documents(path)

    lines = documents[0].text.splitlines()
    assert len(lines) == 500
    assert lines[-1].startswith("modelo: Modelo 497;")
    assert "500" in caplog.text and "truncat" in caplog.text.lower()


def test_extract_xlsm_is_read_like_xlsx(tmp_path: Path) -> None:
    source = write_xlsx(tmp_path / "precios.xlsx")
    target = tmp_path / "macro.xlsm"
    target.write_bytes(source.read_bytes())

    documents = extract_documents(target)

    assert [doc.section for doc in documents] == ["Catalogo", "Planes"]


def test_extract_csv_sniffs_the_delimiter_and_falls_back_to_latin1(tmp_path: Path) -> None:
    documents = extract_documents(write_csv(tmp_path / "lista.csv"))

    assert len(documents) == 1
    document = documents[0]
    assert document.title == "lista"
    assert document.text.splitlines() == [
        "producto: Corolla; precio: 1999.99; nota: usado ñandú",
        "producto: Etios; precio: 1450.5",
    ]
    assert "ñandú" in document.text


def test_extract_tsv_uses_tabs(tmp_path: Path) -> None:
    path = tmp_path / "tabla.tsv"
    path.write_text("producto\tprecio\nCorolla\t1999.99\n", encoding="utf-8")

    document = extract_documents(path)[0]

    assert document.text == "producto: Corolla; precio: 1999.99"


def test_extract_json_list_yields_one_document_per_object_with_dotted_keys(
    tmp_path: Path,
) -> None:
    documents = extract_documents(write_json(tmp_path / "planes.json"))

    assert [doc.title for doc in documents] == ["Plan clásico", "Plan flexible"]
    assert [doc.source for doc in documents] == ["planes.json", "planes.json"]
    first = documents[0].text.splitlines()
    assert "nombre: Plan clásico" in first
    assert "precio: 1999.99" in first
    assert "detalle.cuotas.0: 12" in first
    assert "detalle.cuotas.1: 24" in first
    assert "activo: true" in documents[1].text


def test_extract_json_object_is_a_single_document(tmp_path: Path) -> None:
    path = tmp_path / "negocio.json"
    path.write_text(
        json.dumps({"nombre": "Concesionaria", "planes": [{"nombre": "clásico"}]}),
        encoding="utf-8",
    )

    documents = extract_documents(path)

    assert [doc.title for doc in documents] == ["Concesionaria"]
    assert documents[0].text.splitlines() == ["nombre: Concesionaria", "planes.0.nombre: clásico"]


def test_extract_jsonl_yields_one_document_per_line(tmp_path: Path) -> None:
    documents = extract_documents(write_jsonl(tmp_path / "faq.jsonl"))

    assert len(documents) == 2
    assert [doc.section for doc in documents] == ["line 1", "line 2"]
    assert "pregunta: ¿Cuánto sale el service?" in documents[0].text
    assert "respuesta: Sí, hasta 12 cuotas." in documents[1].text


def test_extract_jsonl_skips_blank_lines(tmp_path: Path) -> None:
    path = tmp_path / "faq.jsonl"
    path.write_text('{"pregunta": "a"}\n\n{"pregunta": "b"}\n', encoding="utf-8")

    assert [doc.section for doc in extract_documents(path)] == ["line 1", "line 3"]


def test_extract_unsupported_extension_raises_loader_error(tmp_path: Path) -> None:
    path = tmp_path / "logo.xyz"
    path.write_bytes(b"\x00\x01")

    with pytest.raises(LoaderError, match="unsupported extension"):
        extract_documents(path)


def test_raw_document_is_immutable() -> None:
    document = RawDocument(title="t", text="body", source="a.md")

    assert document.section is None
    with pytest.raises(dataclasses.FrozenInstanceError):
        document.text = "other"  # type: ignore[misc]
