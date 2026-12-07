# Knowledge fixtures

No binary fixture is committed here. The corpus used by
`tests/unit/adapters/test_kb_loaders.py` and `tests/unit/adapters/test_kb_formats.py` is
generated at test time in a fresh temporary directory, with the real libraries
(`pypdf`, `python-docx`, `openpyxl`), so the tests stay reviewable and the repository
stays free of generated blobs.

`build_corpus()` in `test_kb_formats.py` writes one file per supported format, laid out
the way a real `config/knowledge` folder looks:

| File | Covers |
| --- | --- |
| `garantia.md` | markdown split by heading, accented Spanish text |
| `notas.txt` | plain text split by blank lines |
| `manual.pdf` | two text pages plus one page without text (scanned page warning) |
| `service.docx` | Heading 1/2/3 sections and a table rendered as Markdown |
| `precios.xlsx` | two sheets, a `1999.99` price that must keep its exact text |
| `lista.csv` | `;` delimiter and latin-1 encoding |
| `planes.json` | a list of objects with nested dict/list values |
| `faq.jsonl` | one record per line |
| `roto.pdf` | corrupt PDF, skipped with a reason in the load report |
| `logo.xyz` | unsupported extension, skipped with a reason in the load report |
| `sucursal/financiamiento.md` | nested folder, proves the directory walk is recursive |

Both test modules remove the generated corpus with pytest's temporary directory, so
nothing is left inside the worktree.
