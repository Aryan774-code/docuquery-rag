"""docuquery: local retrieval-augmented Q&A over text and Markdown files.

The three functions exported here return the same JSON-compatible dicts that
the commands print with ``--json``; see ``docs/integration.md``.
"""

from docuquery.api import (
    SCHEMA_VERSION,
    answer_question,
    index_documents,
    search_documents,
)

__version__ = "0.10.0"

__all__ = [
    "SCHEMA_VERSION",
    "__version__",
    "answer_question",
    "index_documents",
    "search_documents",
]
