"""The machine contract: the JSON shapes of ``--json`` output, and functions that return them.

Three functions do what the commands of the same purpose do and return the
dict that the command prints with ``--json``::

    from docuquery import index_documents, search_documents, answer_question

    index_documents("docs", "index.json")
    found = search_documents("index.json", "staging access", top_k=2)
    reply = answer_question("index.json", "Where are the logs stored?")

Every dict carries ``schema_version``. The shapes are written down in
``docs/integration.md`` and do not change inside one minor version.
Failures are raised as the library's own exceptions (``FileNotFoundError``,
:class:`~docuquery.index.IndexFormatError`,
:class:`~docuquery.embeddings.VectorStoreError`,
:class:`~docuquery.embeddings.EmbeddingError`,
:class:`~docuquery.llm.LLMError`); nothing is printed.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from docuquery.embeddings import (
    DEFAULT_WEIGHT,
    Embedder,
    VectorStore,
    VectorStoreError,
    VectorUpdate,
    build_vectors,
    hybrid_search,
    vectors_path,
)
from docuquery.evaluate import EvalReport
from docuquery.formats import OTHER_FORMATS
from docuquery.index import (
    DocIndex,
    IndexFormatError,
    IndexStatus,
    IndexUpdate,
    RetrievedChunk,
    check_index_target,
    choose_chunk_settings,
    choose_jsonl_fields,
    stored_chunk_settings,
    stored_jsonl_fields,
    update_index,
)
from docuquery.llm import ExtractiveClient, LLMClient
from docuquery.qa import Answer, Retriever, ask

SCHEMA_VERSION = 1
MODE_BM25 = "bm25"
MODE_HYBRID = "hybrid"


def search_payload(query: str, hits: Sequence[RetrievedChunk], mode: str = MODE_BM25) -> dict[str, Any]:
    """The JSON object of ``docuquery search --json``."""
    return {
        "schema_version": SCHEMA_VERSION,
        "query": query,
        "mode": mode,
        "results": [hit.to_dict() for hit in hits],
    }


def answer_payload(answer: Answer) -> dict[str, Any]:
    """The JSON object of ``docuquery ask --json``."""
    return {"schema_version": SCHEMA_VERSION, **answer.to_dict()}


def status_payload(
    status: IndexStatus, index: DocIndex, index_path: Path, root: Path
) -> dict[str, Any]:
    """The JSON object of ``docuquery status --json``."""
    return {
        "schema_version": SCHEMA_VERSION,
        "index": index_path.as_posix(),
        "root": root.as_posix(),
        "built_at": index.built_at,
        **status.to_dict(),
    }


def eval_payload(report: EvalReport, mode: str = MODE_BM25) -> dict[str, Any]:
    """The JSON object of ``docuquery eval --json``."""
    return {"schema_version": SCHEMA_VERSION, "mode": mode, **report.to_dict()}


def index_payload(
    update: IndexUpdate,
    index_path: Path,
    vectors: VectorUpdate | None = None,
) -> dict[str, Any]:
    """The JSON object of ``docuquery index --json``.

    ``partial`` is true when at least one file was left out (see ``skipped``).
    ``notes`` lists files with content that has no text to index: JSON Lines
    records without the chosen fields, and HTML pages without visible text.
    ``vectors`` is ``None`` unless an embedder was used.
    """
    index = update.index
    return {
        "schema_version": SCHEMA_VERSION,
        "index": index_path.as_posix(),
        "root": Path(index.root).as_posix(),
        "files": len(index.sources),
        "chunks": len(index.chunks),
        "terms": len(index.bm25.postings),
        "reused": update.reused,
        "added": update.added,
        "changed": update.changed,
        "removed": update.removed,
        "unchanged": len(update.unchanged),
        "undecodable": update.undecodable,
        "skipped": [{"file": name, "reason": reason} for name, reason in update.skipped],
        "partial": bool(update.skipped),
        "notes": [{"file": name, "note": note} for name, note in update.ignored],
        "vectors": None
        if vectors is None
        else {
            "path": vectors_path(index_path).as_posix(),
            "embedder": vectors.store.embedder,
            "dimension": vectors.store.dimension,
            "embedded": vectors.embedded,
            "reused": vectors.reused,
        },
    }


def load_vectors(index_path: Path, index: DocIndex, embedder_name: str | None = None) -> VectorStore:
    """Load the vectors beside ``index_path`` and check that they fit ``index``.

    ``embedder_name`` defaults to the name stored with the vectors.

    Raises:
        VectorStoreError: if there are no vectors, or they do not fit the
            index or the embedder. The message says how to make new ones.
    """
    path = vectors_path(index_path)
    try:
        store = VectorStore.load(path)
    except FileNotFoundError:
        raise VectorStoreError(
            f"no vectors at {path.as_posix()}; run 'docuquery index <dir> --embedder "
            f"{embedder_name or '<name>'}' first"
        ) from None
    except VectorStoreError as exc:
        raise VectorStoreError(
            f"{path.as_posix()}: {exc}; run 'docuquery index <dir> --embedder "
            f"{embedder_name or '<name>'}' to rebuild it"
        ) from None
    store.check(index, embedder_name or store.embedder)
    return store


def hybrid_retriever(
    index: DocIndex,
    store: VectorStore,
    embedder: Embedder,
    *,
    sources: Sequence[str] = (),
    min_score: float | None = None,
    min_similarity: float | None = None,
    weight: float = DEFAULT_WEIGHT,
) -> Retriever:
    """Return ``(query, top_k) -> hits`` doing a hybrid search with these settings."""
    if not 0.0 <= weight <= 1.0:
        raise ValueError("the hybrid weight must be a number between 0 and 1")

    def retrieve(query: str, top_k: int) -> list[RetrievedChunk]:
        return hybrid_search(
            index,
            store,
            embedder,
            query,
            top_k,
            sources=sources,
            min_score=min_score,
            min_similarity=min_similarity,
            weight=weight,
        )

    return retrieve


def index_documents(
    directory: str | os.PathLike[str],
    index_path: str | os.PathLike[str],
    *,
    chunk_size: int | None = None,
    overlap: int | None = None,
    rebuild: bool = False,
    embedder: Embedder | None = None,
    jsonl_text_fields: Sequence[str] | None = None,
    jsonl_title_field: str | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Index ``directory`` into ``index_path`` and return what ``index --json`` prints.

    ``jsonl_text_fields`` and ``jsonl_title_field`` name the fields of a JSON
    Lines record that are indexed (:class:`docuquery.formats.JsonlFields`). One
    that is ``None`` stays as it is in the existing index, also with
    ``rebuild``; in a new index it is ``("text",)`` and ``"title"``.

    With neither ``chunk_size`` nor ``overlap``, both stay as they are in the
    existing index, also with ``rebuild``; in a new index, or next to a value that
    is given, they are 120 and 30.

    An existing index at ``index_path`` is updated unless ``rebuild`` is true.
    With ``embedder``, vectors for a hybrid search are written beside the index.
    Any other file there is only replaced if ``force`` is true, and a document
    inside ``directory`` never is.

    Raises:
        NotADirectoryError: if ``directory`` is not a folder.
        ValueError: if the chunk settings are invalid, ``index_path`` is a document
            or another file that is not an index, or no content was found
            (nothing is written then).
        EmbeddingError: if the embedder fails (the index is not written either).
    """
    root, target = Path(directory), Path(index_path)
    if not root.is_dir():
        raise NotADirectoryError(f"not a directory: {root.as_posix()}")
    check_index_target(target, root, force=force, python=True)
    choose_jsonl_fields(None, jsonl_text_fields, jsonl_title_field)  # are they usable?
    previous: DocIndex | None = None
    old_vectors: VectorStore | None = None
    if rebuild:
        stored, settings = stored_jsonl_fields(target), stored_chunk_settings(target)
    else:
        try:
            previous = DocIndex.load(target)
        except (FileNotFoundError, IndexFormatError):
            previous = None
        if previous is None:
            stored, settings = stored_jsonl_fields(target), stored_chunk_settings(target)
        else:
            stored = previous.jsonl_fields
            settings = (previous.chunk_size, previous.overlap)
        if embedder is not None:
            try:
                old_vectors = VectorStore.load(vectors_path(target))
            except (FileNotFoundError, VectorStoreError):
                old_vectors = None
    chunk_size, overlap = choose_chunk_settings(settings, chunk_size, overlap)
    update = update_index(
        root,
        previous,
        chunk_size=chunk_size,
        overlap=overlap,
        jsonl_fields=choose_jsonl_fields(stored, jsonl_text_fields, jsonl_title_field),
    )
    if not update.index.chunks:
        raise ValueError(f"no .txt or .md content found under {root.as_posix()}{OTHER_FORMATS}")
    vectors = None if embedder is None else build_vectors(update.index, embedder, old_vectors)
    update.index.save(target)
    if vectors is not None:
        vectors.store.save(vectors_path(target))
    return index_payload(update, target, vectors)


def _retriever_for(
    index: DocIndex,
    index_path: Path,
    embedder: Embedder | None,
    sources: Sequence[str],
    min_score: float | None,
    min_similarity: float | None,
    weight: float,
) -> Retriever | None:
    if embedder is None:
        return None
    store = load_vectors(index_path, index, embedder.name)
    return hybrid_retriever(
        index,
        store,
        embedder,
        sources=sources,
        min_score=min_score,
        min_similarity=min_similarity,
        weight=weight,
    )


def search_documents(
    index_path: str | os.PathLike[str],
    query: str,
    *,
    top_k: int = 4,
    sources: Sequence[str] = (),
    min_score: float | None = None,
    embedder: Embedder | None = None,
    weight: float = DEFAULT_WEIGHT,
    min_similarity: float | None = None,
) -> dict[str, Any]:
    """Search the index at ``index_path`` and return what ``search --json`` prints.

    With ``embedder`` the search is hybrid and uses the vectors stored beside
    the index; ``weight`` and ``min_similarity`` only matter then.
    """
    path = Path(index_path)
    index = DocIndex.load(path)
    retriever = _retriever_for(index, path, embedder, sources, min_score, min_similarity, weight)
    if retriever is None:
        hits = index.search(query, top_k=top_k, sources=sources, min_score=min_score)
        return search_payload(query, hits, MODE_BM25)
    return search_payload(query, retriever(query, top_k), MODE_HYBRID)


def answer_question(
    index_path: str | os.PathLike[str],
    question: str,
    *,
    client: LLMClient | None = None,
    top_k: int = 4,
    sources: Sequence[str] = (),
    min_score: float | None = None,
    embedder: Embedder | None = None,
    weight: float = DEFAULT_WEIGHT,
    min_similarity: float | None = None,
) -> dict[str, Any]:
    """Answer ``question`` from the index at ``index_path``; return what ``ask --json`` prints.

    ``client`` defaults to the offline :class:`~docuquery.llm.ExtractiveClient`.
    Pass an :class:`~docuquery.llm.AnthropicClient` to ask Claude.
    """
    path = Path(index_path)
    index = DocIndex.load(path)
    retriever = _retriever_for(index, path, embedder, sources, min_score, min_similarity, weight)
    answer = ask(
        index,
        question,
        client if client is not None else ExtractiveClient(),
        top_k=top_k,
        sources=sources,
        min_score=min_score,
        retriever=retriever,
        mode=MODE_BM25 if retriever is None else MODE_HYBRID,
    )
    return answer_payload(answer)
