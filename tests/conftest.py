"""Shared fixtures: a small document folder written to a temporary directory."""

from __future__ import annotations

from pathlib import Path

import pytest

from docuquery.index import DocIndex, build_index

DOCS: dict[str, str] = {
    "garden.md": (
        "# Garden notes\n\n"
        "Tomatoes need at least six hours of direct sunlight every day.\n"
        "Water the tomato plants early in the morning.\n\n"
        "## Compost\n\n"
        "Compost should be turned once a week so it stays aerated.\n"
    ),
    "kitchen/bread.txt": (
        "Sourdough bread needs a starter that is fed with flour and water.\n"
        "Bake the loaf at 230 degrees for forty minutes.\n"
        "Let the bread cool on a rack before slicing it.\n"
    ),
    "notes.rst": "This file has an unsupported extension and mentions tomatoes.\n",
    ".hidden/secret.md": "Hidden folders are skipped, even when they mention tomatoes.\n",
}


@pytest.fixture
def docs_dir(tmp_path: Path) -> Path:
    """A folder of small documents, including files that must be ignored."""
    root = tmp_path / "docs"
    for relative, content in DOCS.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return root


@pytest.fixture
def index(docs_dir: Path) -> DocIndex:
    """An index built over ``docs_dir`` with small chunks."""
    return build_index(docs_dir, chunk_size=20, overlap=5)
