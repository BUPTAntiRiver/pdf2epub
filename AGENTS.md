# Repository Guidelines

## Project Structure

- `pdf2epub/` contains the Python package. The built-in path runs from `extract.py` through `clean.py` and `structure.py`; `mineru.py` imports MinerU output. Both produce the book model in `model.py` and the shared EPUB writer in `epub.py`.
- `pdf2epub/templates/` holds the fixed XHTML and CSS assets packaged with the project.
- `bin/` provides source-tree launchers; `examples/make_demo.py` generates a synthetic demo book; `scripts/` contains helper scripts. Generated examples are ignored.
- `tests/` uses `test_<module>.py` files. Generated books go under `output/` or temporary directories.

## Development Commands

- `python3 -m pip install -e ".[test]"` installs the package, both console commands, and the Pillow dependency used by demo tests. Install MinerU separately with `requirements-mineru.txt`, following the isolated-environment advice in `README.md`.
- `./bin/pdf2epub input.pdf -o book.epub --overwrite` runs the PyMuPDF/Tesseract path without installation.
- `make demo` regenerates the synthetic example EPUB and report; these outputs are ignored and should not be committed.
- `make test` runs the default suite. `make test-ocr` enables the Tesseract integration test.

## Coding Style

Target Python 3.10+, use four-space indentation, `snake_case` names, and `PascalCase` classes. Start modules with `from __future__ import annotations`; add type hints to public functions and use slotted dataclasses for data models and options. Keep internal helpers prefixed with `_`. Identifiers and docstrings are generally English, while CLI text and documentation are primarily Chinese. No formatter or linter is configured; match the surrounding style and avoid unrelated reformatting.

## Testing Guidelines

Tests use the standard-library `unittest` framework and synthetic or generated inputs. Name test methods `test_<behavior>_<condition>` and add regression cases for cleaning, chapter, footnote, and EPUB changes. Run one test with `python3 -m unittest tests.test_clean.ParagraphMergeTests.test_notes_heading_is_idempotent -v`. The default suite requires PyMuPDF; `make test-ocr` also requires Tesseract and its language data. No coverage threshold is configured.

## Commits and Pull Requests

Git history was unavailable in this checkout, so no repository-specific commit format is prescribed. Use concise imperative subjects. Keep each pull request focused, explain the behavior change and commands run, link an issue when available, and attach a conversion report or rendered excerpt when output formatting changes. Update `README.md` when user-facing options or workflows change.
