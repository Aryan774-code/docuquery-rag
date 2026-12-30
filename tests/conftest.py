"""Shared fixtures: a small document folder written to a temporary directory."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from hypothesis import settings as hypothesis_settings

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
    "notes.log": "This file has an unsupported extension and mentions tomatoes.\n",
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


# Property tests: the "ci" profile makes every run try the same examples, so a
# failure on GitHub can be repeated locally with HYPOTHESIS_PROFILE=ci.
hypothesis_settings.register_profile("ci", derandomize=True, deadline=None, max_examples=200)
hypothesis_settings.register_profile("dev", deadline=None)
hypothesis_settings.register_profile("thorough", deadline=None, max_examples=3000)
hypothesis_settings.load_profile(
    os.environ.get("HYPOTHESIS_PROFILE") or ("ci" if os.environ.get("CI") else "dev")
)
