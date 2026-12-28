"""Document loading and overlapping word-window chunking."""

from __future__ import annotations

import re
from bisect import bisect_left
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

DEFAULT_CHUNK_SIZE = 120
DEFAULT_OVERLAP = 30
SUPPORTED_EXTENSIONS: tuple[str, ...] = (".txt", ".md")

_WORD_SPAN_RE = re.compile(r"\S+")


@dataclass(frozen=True, slots=True)
class Chunk:
    """A contiguous slice of one source document.

    ``start_line`` and ``end_line`` are 1-based and inclusive, so a chunk can be
    cited as ``source:start_line-end_line``.
    """

    id: str
    source: str
    index: int
    text: str
    start_line: int
    end_line: int

    @property
    def citation(self) -> str:
        """Return a human-readable ``path:lines`` reference for this chunk."""
        if self.start_line == self.end_line:
            return f"{self.source}:{self.start_line}"
        return f"{self.source}:{self.start_line}-{self.end_line}"

    def to_dict(self) -> dict[str, Any]:
        """Serialise the chunk to a JSON-compatible dict."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Chunk:
        """Rebuild a chunk from :meth:`to_dict` output."""
        return cls(
            id=str(data["id"]),
            source=str(data["source"]),
            index=int(data["index"]),
            text=str(data["text"]),
            start_line=int(data["start_line"]),
            end_line=int(data["end_line"]),
        )


def chunk_text(
    text: str,
    source: str,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    overlap: int = DEFAULT_OVERLAP,
) -> list[Chunk]:
    """Split ``text`` into windows of ``chunk_size`` words sharing ``overlap`` words.

    The original text between the first and last word of each window is kept
    verbatim (including line breaks), so chunks read like the source file.
    The final window is never a pure subset of the previous one.

    Raises:
        ValueError: if ``chunk_size`` is not positive or ``overlap`` is not in
            ``[0, chunk_size)``.
    """
    if chunk_size <= 0:
        raise ValueError("chunk_size must be a positive integer")
    if not 0 <= overlap < chunk_size:
        raise ValueError("overlap must satisfy 0 <= overlap < chunk_size")

    spans = [match.span() for match in _WORD_SPAN_RE.finditer(text)]
    if not spans:
        return []

    newline_offsets = [offset for offset, char in enumerate(text) if char == "\n"]

    def line_of(offset: int) -> int:
        return bisect_left(newline_offsets, offset) + 1

    step = chunk_size - overlap
    chunks: list[Chunk] = []
    start = 0
    while True:
        end = min(start + chunk_size, len(spans))
        first_char = spans[start][0]
        last_char = spans[end - 1][1]
        index = len(chunks)
        chunks.append(
            Chunk(
                id=f"{source}#{index}",
                source=source,
                index=index,
                text=text[first_char:last_char],
                start_line=line_of(first_char),
                end_line=line_of(last_char - 1),
            )
        )
        if end == len(spans):
            break
        start += step
    return chunks


def iter_documents(
    root: Path, extensions: tuple[str, ...] = SUPPORTED_EXTENSIONS
) -> Iterator[tuple[str, str]]:
    """Yield ``(relative_posix_path, text)`` for each supported file under ``root``.

    Files are visited in sorted order so indexing is deterministic. Hidden
    files and directories (names starting with a dot) are skipped. Bytes that
    are not valid UTF-8 are replaced rather than aborting the run.

    Raises:
        NotADirectoryError: if ``root`` is not an existing directory.
    """
    if not root.is_dir():
        raise NotADirectoryError(f"not a directory: {root}")
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if any(part.startswith(".") for part in relative.parts):
            continue
        if not path.is_file() or path.suffix.lower() not in extensions:
            continue
        yield relative.as_posix(), path.read_text(encoding="utf-8", errors="replace")
