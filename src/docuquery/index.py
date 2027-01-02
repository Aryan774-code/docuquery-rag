"""The on-disk document index: chunks plus a BM25 index, stored as one JSON file."""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath
from typing import Any

from docuquery.bm25 import BM25Index
from docuquery.chunking import (
    DEFAULT_CHUNK_SIZE,
    DEFAULT_OVERLAP,
    SUPPORTED_EXTENSIONS,
    Chunk,
    chunk_text,
    decode_document,
    is_safe_source,
    iter_files,
    validate_chunk_settings,
)
from docuquery.formats import JsonlFields, is_html, is_jsonl, load_document
from docuquery.text import tokenize

# Raise this whenever the file layout, the chunker or the tokenizer changes:
# incremental updates reuse stored chunks and terms only within one version.
FORMAT_VERSION = 8
# Goes up when the same HTML file gives other text than before: the chunks of an
# index with a lower number are then not reused for HTML files.
HTML_READER = 3
# The same for block quotes: the chunks of an index with a lower number do not say
# whether they begin in the middle of a quoted line.
QUOTE_READER = 1
NO_HTML_TEXT = (
    "no visible text was found in it; text that is hidden, or that a script puts "
    "on the page, is not read"
)
DEFAULT_INDEX_PATH = Path(".docuquery") / "index.json"


class IndexFormatError(ValueError):
    """Raised when an index file is missing required fields or has the wrong version."""


@dataclass(frozen=True, slots=True)
class RetrievedChunk:
    """A chunk returned by a search, with its score and 1-based rank.

    For a plain search ``score`` is the BM25 score and the four hybrid fields
    are ``None``. A hybrid search (:func:`docuquery.embeddings.hybrid_search`)
    puts the fused score in ``score`` and fills in the chunk's place in each of
    the two rankings: ``bm25_rank`` and ``bm25_score`` are ``None`` for a chunk
    that shares no term with the query, ``vector_rank`` and ``similarity`` are
    ``None`` for a chunk that a similarity threshold removed.
    """

    chunk: Chunk
    score: float
    rank: int
    bm25_rank: int | None = None
    bm25_score: float | None = None
    vector_rank: int | None = None
    similarity: float | None = None

    @property
    def hybrid(self) -> bool:
        """Whether this hit comes from a hybrid search."""
        return self.bm25_rank is not None or self.vector_rank is not None

    def to_dict(self) -> dict[str, Any]:
        """Serialise the hit to a JSON-compatible dict, with the scores rounded.

        The four hybrid fields are present only for a hit of a hybrid search.
        """
        data: dict[str, Any] = {
            "rank": self.rank,
            "score": round(self.score, 4),
            "citation": self.chunk.citation,
            "chunk_id": self.chunk.id,
            "source": self.chunk.source,
            "start_line": self.chunk.start_line,
            "end_line": self.chunk.end_line,
            "heading": self.chunk.heading,
            "text": self.chunk.text,
        }
        if self.hybrid:
            data["bm25_rank"] = self.bm25_rank
            data["bm25_score"] = None if self.bm25_score is None else round(self.bm25_score, 4)
            data["vector_rank"] = self.vector_rank
            data["similarity"] = None if self.similarity is None else round(self.similarity, 4)
        return data


def chunk_terms(chunk: Chunk) -> list[str]:
    """Return the index terms of ``chunk``, including its heading context.

    Heading terms that the text does not contain are added once each. A chunk
    from the middle of a section can then be found by the section's title,
    while a chunk that already shows its heading is not counted twice.
    """
    terms = tokenize(chunk.text)
    present = set(terms)
    context = dict.fromkeys(tokenize(chunk.heading))
    return terms + [term for term in context if term not in present]


@dataclass
class DocIndex:
    """Chunks of a document folder together with their BM25 index.

    ``sources`` lists the files that produced chunks. ``files`` maps every file
    that was read, including empty ones, to the SHA-256 of its bytes.
    ``html_reader`` is the version of the HTML reader that made the chunks, and
    ``quote_reader`` that of the code that follows block quotes.
    """

    chunks: list[Chunk]
    bm25: BM25Index
    root: str = ""
    chunk_size: int = DEFAULT_CHUNK_SIZE
    overlap: int = DEFAULT_OVERLAP
    built_at: str = ""
    sources: list[str] = field(default_factory=list)
    files: dict[str, str] = field(default_factory=dict)
    jsonl_fields: JsonlFields = field(default_factory=JsonlFields)
    html_reader: int = HTML_READER
    quote_reader: int = QUOTE_READER

    def search(
        self,
        query: str,
        top_k: int = 4,
        *,
        sources: Sequence[str] = (),
        min_score: float | None = None,
    ) -> list[RetrievedChunk]:
        """Return the ``top_k`` chunks that best match ``query``, best first.

        ``sources`` is a list of shell-style patterns such as ``guides/*.md``;
        when it is not empty, only chunks whose source path matches at least
        one of them are returned. A ``*`` also matches ``/``, and letter case
        matters. ``min_score`` drops chunks with a lower BM25 score. Both are
        applied before ``top_k``, and ranks count the chunks that are left.
        """
        if top_k <= 0:
            return []
        scores = self.bm25.scores(tokenize(query))
        ranked = sorted(scores.items(), key=lambda item: (-item[1], item[0]))
        hits: list[RetrievedChunk] = []
        for doc_id, score in ranked:
            chunk = self.chunks[doc_id]
            if min_score is not None and score < min_score:
                break
            if sources and not any(fnmatchcase(chunk.source, pattern) for pattern in sources):
                continue
            hits.append(RetrievedChunk(chunk=chunk, score=score, rank=len(hits) + 1))
            if len(hits) == top_k:
                break
        return hits

    def to_dict(self) -> dict[str, Any]:
        """Serialise the whole index to a JSON-compatible dict."""
        return {
            "format_version": FORMAT_VERSION,
            "root": self.root,
            "chunk_size": self.chunk_size,
            "overlap": self.overlap,
            "built_at": self.built_at,
            "sources": self.sources,
            "files": self.files,
            "jsonl_text_fields": list(self.jsonl_fields.text),
            "jsonl_title_field": self.jsonl_fields.title,
            "html_reader": self.html_reader,
            "quote_reader": self.quote_reader,
            "chunks": [chunk.to_dict() for chunk in self.chunks],
            "bm25": self.bm25.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> DocIndex:
        """Rebuild an index from :meth:`to_dict` output.

        Raises:
            IndexFormatError: if the data is not a supported index.
        """
        if not isinstance(data, dict) or "format_version" not in data:
            raise IndexFormatError("not a docuquery index (no format_version)")
        if data["format_version"] != FORMAT_VERSION:
            raise IndexFormatError(
                f"unsupported index format {data['format_version']!r} "
                f"(this version of docuquery uses format {FORMAT_VERSION})"
            )
        try:
            index = cls(
                chunks=[Chunk.from_dict(item) for item in data["chunks"]],
                bm25=BM25Index.from_dict(data["bm25"]),
                root=str(data.get("root", "")),
                chunk_size=int(data["chunk_size"]),
                overlap=int(data["overlap"]),
                built_at=str(data.get("built_at", "")),
                sources=[str(source) for source in data["sources"]],
                files={str(name): str(digest) for name, digest in data["files"].items()},
                jsonl_fields=_stored_jsonl_fields(data),
                html_reader=int(data.get("html_reader", 1)),  # up to 0.5.1 there was none
                quote_reader=int(data.get("quote_reader", 0)),  # up to 0.9.0 there was none
            )
            validate_chunk_settings(index.chunk_size, index.overlap)
        except (AttributeError, KeyError, OverflowError, TypeError, ValueError) as exc:
            raise IndexFormatError(f"index file is malformed: {exc!r}") from exc
        if len(index.bm25) != len(index.chunks):
            raise IndexFormatError("index file is inconsistent: chunk and posting counts differ")
        for name in (*index.files, *index.sources):
            if not is_safe_source(name):
                raise IndexFormatError(
                    f"index file is malformed: {name!r} is not a path inside the folder"
                )
        known = set(index.files)
        for name in (*index.sources, *(chunk.source for chunk in index.chunks)):
            if name not in known:
                raise IndexFormatError(
                    f"index file is inconsistent: {name!r} is not among the indexed files"
                )
        return index

    def save(self, path: Path) -> None:
        """Write the index to ``path`` as JSON, creating parent directories.

        The file is written next to ``path`` and then moved into place, so an
        interrupted run does not leave a half-written index behind.
        """
        data = self.to_dict()
        try:
            payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
        except UnicodeEncodeError:  # a file name that is not valid Unicode
            payload = json.dumps(data).encode("ascii")
        path = path.resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        try:
            temporary.write_bytes(payload)
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    @classmethod
    def load(cls, path: Path) -> DocIndex:
        """Read an index previously written by :meth:`save`.

        Raises:
            FileNotFoundError: if ``path`` does not exist.
            IndexFormatError: if the file is not a valid index.
        """
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
            raise IndexFormatError(f"index file is not valid JSON: {exc}") from exc
        return cls.from_dict(data)


def _stored_jsonl_fields(data: dict[str, Any]) -> JsonlFields:
    """Read the JSON Lines fields of an index file; one written before 0.5 has none."""
    defaults = JsonlFields()
    names = data.get("jsonl_text_fields", list(defaults.text))
    if not isinstance(names, list):
        raise ValueError("jsonl_text_fields must be a list of field names")
    return JsonlFields(text=tuple(names), title=data.get("jsonl_title_field", defaults.title))


def choose_jsonl_fields(
    stored: JsonlFields | None, text: Sequence[str] | None = None, title: str | None = None
) -> JsonlFields:
    """The JSON Lines fields to index with: what is given, else what the index has.

    ``stored`` are the fields of the existing index, if there is one. ``text``
    and ``title`` are looked at separately: one that is ``None`` keeps its
    stored value, or the default when nothing is stored.

    Raises:
        ValueError: if a given name is not usable (see :class:`JsonlFields`).
    """
    base = stored or JsonlFields()
    return JsonlFields(
        text=base.text if text is None else tuple(text),
        title=base.title if title is None else title,
    )


def stored_jsonl_fields(path: Path) -> JsonlFields | None:
    """The JSON Lines fields of the index at ``path``, or None if it cannot be read.

    An index of another format version has them too, so an upgrade keeps them.
    """
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if "format_version" not in data:
            return None
        if data["format_version"] == FORMAT_VERSION:
            return DocIndex.from_dict(data).jsonl_fields
        return _stored_jsonl_fields(data)
    except (AttributeError, OSError, RecursionError, TypeError, ValueError):
        return None


def stored_chunk_settings(path: Path) -> tuple[int, int] | None:
    """The chunk size and overlap of the index at ``path``, or None if they cannot be read.

    An index of another format version has them too, so an upgrade keeps them.
    """
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if "format_version" not in data:
            return None
        if data["format_version"] == FORMAT_VERSION:
            index = DocIndex.from_dict(data)
            return index.chunk_size, index.overlap
        chunk_size, overlap = data["chunk_size"], data["overlap"]
        if type(chunk_size) is not int or type(overlap) is not int:
            return None
        validate_chunk_settings(chunk_size, overlap)
    except (AttributeError, KeyError, OSError, RecursionError, TypeError, ValueError):
        return None
    return chunk_size, overlap


def choose_chunk_settings(
    stored: tuple[int, int] | None, chunk_size: int | None = None, overlap: int | None = None
) -> tuple[int, int]:
    """The chunk size and overlap to index with.

    ``stored`` are those of the existing index, if there is one. They are used
    when neither value is given. The two depend on each other, so as soon as one
    is given the other one is the default, not the stored value.
    """
    if chunk_size is None and overlap is None and stored is not None:
        return stored
    return (
        DEFAULT_CHUNK_SIZE if chunk_size is None else chunk_size,
        DEFAULT_OVERLAP if overlap is None else overlap,
    )


def is_index_file(path: Path) -> bool:
    """Whether ``path`` holds a docuquery index of any format version.

    This is checked before a file is replaced, see :func:`check_index_target`.
    """
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return False
    return isinstance(data, dict) and "format_version" in data and "chunks" in data


def check_index_target(
    path: Path, directory: Path, *, force: bool = False, python: bool = False
) -> None:
    """Make sure that writing an index of ``directory`` to ``path`` destroys no other file.

    With ``force`` a file that is not an index may be replaced, but still no
    document in ``directory``. ``python`` makes the message name the arguments of
    a Python function instead of the command line options.

    Raises:
        ValueError: if the index may not be written there.
    """
    option, other, forcing = (
        ("index_path", "index_path", "force=True")
        if python
        else ("--index", "--index path", "--force")
    )
    if (
        path.suffix.lower() in SUPPORTED_EXTENSIONS
        and directory.resolve() in path.resolve().parents
    ):
        raise ValueError(
            f"{option} {path.as_posix()} is a document path inside "
            f"{directory.as_posix()}; choose a name such as index.json"
        )
    if path.is_file() and not force and not is_index_file(path):
        raise ValueError(
            f"{path.as_posix()} exists and is not a docuquery index; "
            f"choose another {other}, or pass {forcing} to replace the file"
        )


@dataclass(frozen=True, slots=True)
class IndexUpdate:
    """A freshly built index and how the files compare with the previous one.

    ``reused`` tells whether stored chunks could be reused at all; without a
    compatible previous index every file is listed in ``added``. ``undecodable``
    lists files that could not be decoded and were indexed with replacements.
    ``skipped`` lists ``(file, reason)`` for files that were left out: files
    that could not be read, folders that could not be listed, links that lead
    out of the document folder, and JSON Lines files of which some lines are not JSON objects (the other lines
    of such a file are indexed). ``ignored`` lists ``(file, note)`` for JSON
    Lines files with records that have no text in the chosen fields, and for
    HTML files without visible text; that is not an error.
    """

    index: DocIndex
    reused: bool
    added: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    undecodable: list[str] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)
    ignored: list[tuple[str, str]] = field(default_factory=list)


def _read_files(
    root: Path, skipped: list[tuple[str, str]]
) -> Iterator[tuple[str, bytes]]:
    """Yield ``(source, bytes)`` for each readable document under ``root``.

    Files that cannot be read, folders that cannot be listed, and links that
    lead out of ``root``, are added to ``skipped`` with the reason instead of
    ending the run.
    """
    for source, path in iter_files(root, on_skip=lambda name, why: skipped.append((name, why))):
        try:
            yield source, path.read_bytes()
        except OSError as exc:
            skipped.append((source, f"it cannot be read ({exc.strerror or type(exc).__name__})"))


def update_index(
    root: Path,
    previous: DocIndex | None = None,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    overlap: int = DEFAULT_OVERLAP,
    jsonl_fields: JsonlFields | None = None,
) -> IndexUpdate:
    """Index ``root``, reusing chunks of ``previous`` for files that did not change.

    A file counts as unchanged only if the SHA-256 of its bytes is the same, so
    every file is still read. ``previous`` is ignored if it was built with other
    chunk settings. It is not modified. The result is identical to a full build.

    ``jsonl_fields`` says which fields of a JSON Lines record are indexed; left
    out, they are those of ``previous``, or the defaults without one. If
    ``previous`` was built with other fields, the ``.jsonl`` files are chunked
    again although they did not change; all other files are still reused. The
    same goes for HTML files that an older version of the reader read, and for
    files with a ``>`` in an index that does not say where block quotes are cut.
    """
    validate_chunk_settings(chunk_size, overlap)
    if jsonl_fields is None:
        jsonl_fields = choose_jsonl_fields(None if previous is None else previous.jsonl_fields)
    if previous is not None and (previous.chunk_size, previous.overlap) != (chunk_size, overlap):
        previous = None

    stored: dict[str, list[tuple[Chunk, dict[str, int]]]] = {}
    old_files: dict[str, str] = {}
    other_fields = previous is not None and previous.jsonl_fields != jsonl_fields
    other_reader = previous is not None and previous.html_reader != HTML_READER
    other_quotes = previous is not None and previous.quote_reader != QUOTE_READER
    if previous is not None:
        old_files = previous.files
        for chunk, counts in zip(previous.chunks, previous.bm25.term_counts()):
            stored.setdefault(chunk.source, []).append((chunk, counts))

    index = DocIndex(
        chunks=[],
        bm25=BM25Index(),
        root=str(root),
        chunk_size=chunk_size,
        overlap=overlap,
        built_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        jsonl_fields=jsonl_fields,
    )
    update = IndexUpdate(index=index, reused=previous is not None)
    for source, data in _read_files(root, update.skipped):
        digest = hashlib.sha256(data).hexdigest()
        index.files[source] = digest
        text, is_valid = decode_document(data, source)
        if not is_valid:
            update.undecodable.append(source)

        same_file = old_files.get(source) == digest
        reuse = same_file and not (
            (other_fields and is_jsonl(source))
            or (other_reader and is_html(source))
            # A JSON string can hold the ">" of a quote as an escape.
            or (other_quotes and (">" in text or is_jsonl(source)))
        )
        document = load_document(text, source, jsonl_fields, parse=not reuse)
        update.skipped.extend((source, reason) for reason in document.left_out)
        update.ignored.extend((source, note) for note in document.ignored)
        if reuse:
            update.unchanged.append(source)
            for chunk, counts in stored.get(source, []):
                index.chunks.append(chunk)
                index.bm25.add_counts(counts)
        else:
            if same_file:
                update.unchanged.append(source)
            else:
                (update.changed if source in old_files else update.added).append(source)
            if document.parts is None:  # .txt and .md
                fresh = chunk_text(text, source, chunk_size=chunk_size, overlap=overlap)
            else:
                fresh = document.chunks(chunk_size=chunk_size, overlap=overlap)
            for chunk in fresh:
                index.chunks.append(chunk)
                index.bm25.add(chunk_terms(chunk))
        if index.chunks and index.chunks[-1].source == source:
            index.sources.append(source)
        elif is_html(source) and text.strip():
            update.ignored.append((source, NO_HTML_TEXT))
    update.removed.extend(source for source in old_files if source not in index.files)
    return update


def build_index(
    root: Path,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    overlap: int = DEFAULT_OVERLAP,
    jsonl_fields: JsonlFields | None = None,
) -> DocIndex:
    """Chunk every supported file under ``root`` and index the chunks with BM25."""
    return update_index(
        root, chunk_size=chunk_size, overlap=overlap, jsonl_fields=jsonl_fields
    ).index


@dataclass(frozen=True, slots=True)
class IndexStatus:
    """How the files in a folder compare with the files an index was built from.

    ``skipped`` lists ``(file, reason)`` for files that could not be compared,
    and for folders that could not be listed. Files of the index that are
    skipped, or are in such a folder, count as removed.
    """

    changed: list[str] = field(default_factory=list)
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)

    @property
    def stale(self) -> bool:
        """Whether any file was changed, added or removed since the index was built."""
        return bool(self.changed or self.added or self.removed)

    @property
    def unreadable(self) -> list[str]:
        """The files in ``removed`` that were skipped or are in a folder that was."""
        names = {name for name, _ in self.skipped}
        return [
            source
            for source in self.removed
            if source in names or any(str(up) in names for up in PurePosixPath(source).parents)
        ]

    def to_dict(self) -> dict[str, Any]:
        """Serialise the comparison to a JSON-compatible dict."""
        return {
            "stale": self.stale,
            "changed": self.changed,
            "added": self.added,
            "removed": self.removed,
            "unchanged": len(self.unchanged),
            "skipped": [{"file": name, "reason": reason} for name, reason in self.skipped],
        }


def index_status(index: DocIndex, root: Path) -> IndexStatus:
    """Compare the SHA-256 of every document under ``root`` with those in ``index``.

    Every file is read, nothing is written.

    Raises:
        NotADirectoryError: if ``root`` is not an existing directory.
    """
    status = IndexStatus()
    seen: set[str] = set()
    for source, data in _read_files(root, status.skipped):
        seen.add(source)
        stored = index.files.get(source)
        if stored is None:
            status.added.append(source)
        elif stored == hashlib.sha256(data).hexdigest():
            status.unchanged.append(source)
        else:
            status.changed.append(source)
    status.removed.extend(source for source in index.files if source not in seen)
    return status
