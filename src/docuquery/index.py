"""The on-disk document index: chunks plus a BM25 index, stored as one JSON file."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from docuquery.bm25 import BM25Index
from docuquery.chunking import (
    DEFAULT_CHUNK_SIZE,
    DEFAULT_OVERLAP,
    Chunk,
    chunk_text,
    iter_documents,
)
from docuquery.text import tokenize

FORMAT_VERSION = 1
DEFAULT_INDEX_PATH = Path(".docuquery") / "index.json"


class IndexFormatError(ValueError):
    """Raised when an index file is missing required fields or has the wrong version."""


@dataclass(frozen=True, slots=True)
class RetrievedChunk:
    """A chunk returned by a search, with its BM25 score and 1-based rank."""

    chunk: Chunk
    score: float
    rank: int


@dataclass
class DocIndex:
    """Chunks of a document folder together with their BM25 index."""

    chunks: list[Chunk]
    bm25: BM25Index
    root: str = ""
    chunk_size: int = DEFAULT_CHUNK_SIZE
    overlap: int = DEFAULT_OVERLAP
    built_at: str = ""
    sources: list[str] = field(default_factory=list)

    def search(self, query: str, top_k: int = 4) -> list[RetrievedChunk]:
        """Return the ``top_k`` chunks that best match ``query``, best first."""
        hits = self.bm25.search(tokenize(query), top_k=top_k)
        return [
            RetrievedChunk(chunk=self.chunks[doc_id], score=score, rank=rank)
            for rank, (doc_id, score) in enumerate(hits, start=1)
        ]

    def to_dict(self) -> dict[str, Any]:
        """Serialise the whole index to a JSON-compatible dict."""
        return {
            "format_version": FORMAT_VERSION,
            "root": self.root,
            "chunk_size": self.chunk_size,
            "overlap": self.overlap,
            "built_at": self.built_at,
            "sources": self.sources,
            "chunks": [chunk.to_dict() for chunk in self.chunks],
            "bm25": self.bm25.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> DocIndex:
        """Rebuild an index from :meth:`to_dict` output.

        Raises:
            IndexFormatError: if the data is not a supported index.
        """
        if not isinstance(data, dict) or data.get("format_version") != FORMAT_VERSION:
            raise IndexFormatError(
                f"unsupported index format (expected format_version {FORMAT_VERSION})"
            )
        try:
            chunks = [Chunk.from_dict(item) for item in data["chunks"]]
            bm25 = BM25Index.from_dict(data["bm25"])
        except (KeyError, TypeError, ValueError) as exc:
            raise IndexFormatError(f"index file is malformed: {exc!r}") from exc
        if len(bm25) != len(chunks):
            raise IndexFormatError("index file is inconsistent: chunk and posting counts differ")
        return cls(
            chunks=chunks,
            bm25=bm25,
            root=str(data.get("root", "")),
            chunk_size=int(data.get("chunk_size", DEFAULT_CHUNK_SIZE)),
            overlap=int(data.get("overlap", DEFAULT_OVERLAP)),
            built_at=str(data.get("built_at", "")),
            sources=[str(source) for source in data.get("sources", [])],
        )

    def save(self, path: Path) -> None:
        """Write the index to ``path`` as JSON, creating parent directories."""
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), ensure_ascii=False), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> DocIndex:
        """Read an index previously written by :meth:`save`.

        Raises:
            FileNotFoundError: if ``path`` does not exist.
            IndexFormatError: if the file is not a valid index.
        """
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise IndexFormatError(f"index file is not valid JSON: {exc}") from exc
        return cls.from_dict(data)


def build_index(
    root: Path,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    overlap: int = DEFAULT_OVERLAP,
) -> DocIndex:
    """Chunk every supported file under ``root`` and index the chunks with BM25."""
    chunks: list[Chunk] = []
    sources: list[str] = []
    bm25 = BM25Index()
    for source, text in iter_documents(root):
        file_chunks = chunk_text(text, source, chunk_size=chunk_size, overlap=overlap)
        if not file_chunks:
            continue
        sources.append(source)
        for chunk in file_chunks:
            bm25.add(tokenize(chunk.text))
            chunks.append(chunk)
    return DocIndex(
        chunks=chunks,
        bm25=bm25,
        root=str(root),
        chunk_size=chunk_size,
        overlap=overlap,
        built_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        sources=sources,
    )
