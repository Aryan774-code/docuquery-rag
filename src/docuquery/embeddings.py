"""Optional hybrid search: embedding vectors next to the BM25 index.

Nothing in this module runs unless it is asked for. An index built without
``--embedder`` has no vectors, and ``search`` without ``--hybrid`` never reads
them.

* :class:`Embedder` is the interface: a ``name`` and an ``embed`` method.
* :class:`HttpEmbedder` talks to any OpenAI-compatible ``/v1/embeddings``
  address with the standard library only. That covers local servers such as
  Ollama.
* :class:`SentenceTransformerEmbedder` wraps the optional
  ``sentence-transformers`` package (the ``embeddings`` extra). It is imported
  only when that back end is chosen.
* :class:`VectorStore` holds one unit vector per chunk and is saved beside the
  index, tied to the embedder's name, the vector dimension and the index it
  was built from.
* :func:`hybrid_search` ranks by BM25 and by cosine similarity and combines
  the two rankings with weighted reciprocal rank fusion.
"""

from __future__ import annotations

import base64
import hashlib
import http.client
import importlib
import json
import math
import os
import sys
import urllib.error
import urllib.request
from array import array
from collections.abc import Sequence
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from operator import mul
from pathlib import Path
from typing import Any, Protocol, runtime_checkable
from urllib.parse import urlsplit, urlunsplit

from docuquery.chunking import Chunk
from docuquery.index import FORMAT_VERSION, DocIndex, RetrievedChunk
from docuquery.net import check_http_url
from docuquery.text import tokenize

VECTORS_FORMAT_VERSION = 1
EMBEDDINGS_URL_ENV_VAR = "DOCUQUERY_EMBEDDINGS_URL"
EMBEDDINGS_KEY_ENV_VAR = "DOCUQUERY_EMBEDDINGS_API_KEY"

DEFAULT_WEIGHT = 0.5
RRF_K = 60
DEFAULT_EMBED_TIMEOUT = 60.0
DEFAULT_BATCH_SIZE = 32

HTTP_PREFIX = "http:"
SENTENCE_TRANSFORMERS_PREFIX = "sentence-transformers:"


# How much of an error reply is read, and how much of it an error message shows.
_DETAIL_BYTES = 2000
_SHOWN_CHARACTERS = 300


class EmbeddingError(RuntimeError):
    """Raised when an embedder cannot produce usable vectors."""


class VectorStoreError(ValueError):
    """Raised when stored vectors are missing, damaged or do not fit the index or embedder."""


@runtime_checkable
class Embedder(Protocol):
    """Anything that can turn texts into vectors.

    ``name`` identifies the model, for example ``http:nomic-embed-text``.
    Vectors are stored under that name and can only be searched with an
    embedder of the same name. ``embed`` returns one vector per text, in
    order, all of the same length.
    """

    name: str

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Return one vector for each of ``texts``."""
        ...


def embeddings_endpoint(url: str) -> str:
    """Return the full ``/v1/embeddings`` address for ``url``.

    ``http://host:11434``, ``http://host:11434/v1`` and
    ``http://host:11434/v1/embeddings`` all give the last form. A path that
    already ends in ``/embeddings`` is kept as it is.
    """
    parts = urlsplit(check_http_url(url, "the embeddings address"))
    path = parts.path.rstrip("/")
    if not path.endswith("/embeddings"):
        path += "/embeddings" if path.endswith("/v1") else "/v1/embeddings"
    return urlunsplit((parts.scheme, parts.netloc, path, parts.query, ""))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse redirects, so a request (and its key) only goes to the configured address."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


class HttpEmbedder:
    """Client for an OpenAI-compatible ``POST /v1/embeddings`` endpoint.

    The request body is ``{"model": ..., "input": [texts]}`` and the reply is
    expected to hold ``data``, a list of objects with an ``embedding`` and
    usually an ``index``. Only the standard library is used.

    ``api_key``, if given, is sent as ``Authorization: Bearer`` to that
    address and nowhere else: redirects are not followed. It is never part of
    an error message.
    """

    def __init__(
        self,
        url: str,
        model: str,
        *,
        api_key: str | None = None,
        timeout: float = DEFAULT_EMBED_TIMEOUT,
        batch_size: int = DEFAULT_BATCH_SIZE,
    ) -> None:
        if not model.strip():
            raise ValueError("the embedding model name is empty")
        if batch_size <= 0:
            raise ValueError("batch_size must be positive")
        self.endpoint = embeddings_endpoint(url)
        self.model = model.strip()
        self.name = f"{HTTP_PREFIX}{self.model}"
        self.timeout = timeout
        self.batch_size = batch_size
        self._api_key = api_key or None
        self._opener = urllib.request.build_opener(_NoRedirect)

    def _clean(self, text: object) -> str:
        """Return the start of ``text`` on one line, without the API key."""
        # The key goes first: a key that is cut in half would not be found.
        message = str(text)
        if self._api_key:
            message = message.replace(self._api_key, "***")
        return " ".join(message.split())[:_SHOWN_CHARACTERS]

    def _read_detail(self, error: urllib.error.HTTPError) -> str:
        """Read the start of an error reply, leaving out a key that is cut off at its end."""
        raw = error.read(_DETAIL_BYTES)
        text = raw.decode("utf-8", errors="replace")
        if self._api_key and len(raw) == _DETAIL_BYTES:
            for length in range(len(self._api_key) - 1, 0, -1):
                if text.endswith(self._api_key[:length]):
                    return text[:-length]
        return text

    def _post(self, texts: Sequence[str]) -> Any:
        body = json.dumps({"model": self.model, "input": list(texts)}).encode("utf-8")
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        request = urllib.request.Request(self.endpoint, data=body, headers=headers, method="POST")
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            with exc:
                detail = self._read_detail(exc)
            raise EmbeddingError(
                f"the embeddings server at {self.endpoint} answered HTTP {exc.code}: "
                f"{self._clean(detail) or exc.reason}"
            ) from None
        except (OSError, ValueError, http.client.HTTPException) as exc:
            # URLError, timeouts, refused connections, and replies that are not HTTP.
            reason = getattr(exc, "reason", None) or repr(exc)
            raise EmbeddingError(
                f"the embeddings server at {self.endpoint} could not be reached: "
                f"{self._clean(reason)}"
            ) from None
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError):
            raise EmbeddingError(
                f"the embeddings server at {self.endpoint} did not answer with JSON"
            ) from None

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Embed ``texts`` in batches of ``batch_size`` and return the vectors in order."""
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self.batch_size):
            batch = texts[start : start + self.batch_size]
            reply = self._post(batch)
            data = reply.get("data") if isinstance(reply, dict) else None
            if not isinstance(data, list) or len(data) != len(batch):
                raise EmbeddingError(
                    f"the embeddings server at {self.endpoint} returned "
                    f"{len(data) if isinstance(data, list) else 'no'} vectors for "
                    f"{len(batch)} texts"
                )
            try:
                if all(isinstance(item.get("index"), int) for item in data):
                    data = sorted(data, key=lambda item: item["index"])
                vectors.extend([float(number) for number in item["embedding"]] for item in data)
            except (AttributeError, KeyError, TypeError, ValueError):
                raise EmbeddingError(
                    f"the embeddings server at {self.endpoint} returned data without "
                    "a list of numbers under 'embedding'"
                ) from None
        return vectors


class SentenceTransformerEmbedder:
    """Local embeddings through the optional ``sentence-transformers`` package.

    The package is imported when this class is created, not when docuquery
    starts. Loading a model by name makes that package download it on first
    use; docuquery itself never downloads anything.
    """

    def __init__(self, model: str) -> None:
        if not model.strip():
            raise ValueError("the embedding model name is empty")
        try:
            module = importlib.import_module("sentence_transformers")
        except ImportError as exc:
            raise EmbeddingError(
                "the 'sentence-transformers' package is not installed; "
                'install it with: pip install "docuquery-rag[embeddings]"'
            ) from exc
        self.model = model.strip()
        self.name = f"{SENTENCE_TRANSFORMERS_PREFIX}{self.model}"
        try:
            self._model = module.SentenceTransformer(self.model)
        except Exception as exc:  # the library's error types are only known when it is installed
            raise EmbeddingError(
                f"the model {self.model!r} could not be loaded: {type(exc).__name__}: {exc}"
            ) from exc

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Encode ``texts`` with the loaded model."""
        try:
            rows = self._model.encode(list(texts))
            return [[float(number) for number in row] for row in rows]
        except Exception as exc:
            raise EmbeddingError(f"embedding failed: {type(exc).__name__}: {exc}") from exc


def make_embedder(
    name: str, *, url: str | None = None, api_key: str | None = None
) -> Embedder:
    """Create the built-in embedder called ``name``.

    ``http:<model>`` needs ``url``, the address of an OpenAI-compatible
    server, and uses ``api_key`` if one is given.
    ``sentence-transformers:<model>`` needs the ``embeddings`` extra.

    Raises:
        ValueError: if the name or the address cannot be used.
        EmbeddingError: if the optional package or the model cannot be loaded.
    """
    if name.startswith(HTTP_PREFIX):
        if not url:
            raise ValueError(
                f"the embedder {name!r} needs the address of an OpenAI-compatible server: "
                f"pass --embeddings-url or set {EMBEDDINGS_URL_ENV_VAR}"
            )
        return HttpEmbedder(url, name[len(HTTP_PREFIX) :], api_key=api_key)
    if name.startswith(SENTENCE_TRANSFORMERS_PREFIX):
        return SentenceTransformerEmbedder(name[len(SENTENCE_TRANSFORMERS_PREFIX) :])
    raise ValueError(
        f"unknown embedder {name!r}; use http:<model> or sentence-transformers:<model>"
    )


def vectors_path(index_path: Path) -> Path:
    """Where the vectors of the index at ``index_path`` are kept: ``index.vectors.json``."""
    return index_path.with_suffix(".vectors.json")


def index_fingerprint(index: DocIndex) -> str:
    """A digest of what the chunks of ``index`` were made from.

    It changes when a file changes, is added or removed, and when the chunk
    settings or the index format change. Vectors are only used with an index
    of the same fingerprint and the same chunk texts (:meth:`VectorStore.fits`).
    """
    parts = [FORMAT_VERSION, index.chunk_size, index.overlap, len(index.chunks)]
    payload = json.dumps([parts, sorted(index.files.items())], ensure_ascii=True)
    return hashlib.sha256(payload.encode("ascii")).hexdigest()


def embedding_text(chunk: Chunk) -> str:
    """The text that is embedded for ``chunk``: its heading path, then its text."""
    return f"{chunk.heading}\n{chunk.text}" if chunk.heading else chunk.text


def _key(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="surrogatepass")).hexdigest()[:32]


def _unit(vector: Sequence[float], what: str) -> array[float]:
    """Return ``vector`` scaled to length 1 (a zero vector stays zero)."""
    try:
        numbers = [float(number) for number in vector]
    except (TypeError, ValueError):
        raise EmbeddingError(f"the embedder returned something that is not a vector for {what}")
    if not numbers:
        raise EmbeddingError(f"the embedder returned an empty vector for {what}")
    if not all(math.isfinite(number) for number in numbers):
        raise EmbeddingError(f"the embedder returned a vector with NaN or infinity for {what}")
    norm = math.sqrt(sum(number * number for number in numbers))
    if norm > 0.0:
        numbers = [number / norm for number in numbers]
    return array("f", numbers)


@dataclass
class VectorStore:
    """One unit vector per chunk of an index.

    ``embedder`` is the name of the embedder that made the vectors,
    ``dimension`` their length and ``fingerprint`` the
    :func:`index_fingerprint` of the index they belong to. ``keys`` holds a
    digest of the text each vector was made from, which is what lets a later
    run reuse the vectors of chunks that did not change.
    """

    embedder: str
    dimension: int
    fingerprint: str
    keys: list[str] = field(default_factory=list)
    vectors: list[array[float]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Serialise the store; the vectors become base64 of little-endian 32-bit floats."""
        packed = array("f")
        for vector in self.vectors:
            packed.extend(vector)
        if sys.byteorder == "big":  # pragma: no cover - not reachable on CI hardware
            packed.byteswap()
        return {
            "vectors_format": VECTORS_FORMAT_VERSION,
            "embedder": self.embedder,
            "dimension": self.dimension,
            "count": len(self.vectors),
            "index_fingerprint": self.fingerprint,
            "keys": self.keys,
            "data": base64.b64encode(packed.tobytes()).decode("ascii"),
        }

    @classmethod
    def from_dict(cls, data: Any) -> VectorStore:
        """Rebuild a store from :meth:`to_dict` output.

        Raises:
            VectorStoreError: if the data is not a supported vectors file.
        """
        if not isinstance(data, dict) or "vectors_format" not in data:
            raise VectorStoreError("not a docuquery vectors file (no vectors_format)")
        if data["vectors_format"] != VECTORS_FORMAT_VERSION:
            raise VectorStoreError(
                f"unsupported vectors format {data['vectors_format']!r} "
                f"(this version of docuquery uses format {VECTORS_FORMAT_VERSION})"
            )
        try:
            embedder, fingerprint = data["embedder"], data["index_fingerprint"]
            dimension, count, keys = data["dimension"], data["count"], data["keys"]
            packed = array("f")
            packed.frombytes(base64.b64decode(data["data"], validate=True))
        except (KeyError, TypeError, ValueError) as exc:
            raise VectorStoreError(f"vectors file is malformed: {exc!r}") from exc
        if sys.byteorder == "big":  # pragma: no cover - not reachable on CI hardware
            packed.byteswap()
        if (
            not isinstance(embedder, str)
            or not isinstance(fingerprint, str)
            or type(dimension) is not int
            or type(count) is not int
            or dimension <= 0
            or count < 0
            or not isinstance(keys, list)
            or len(keys) != count
            or not all(isinstance(key, str) for key in keys)
            or len(packed) != count * dimension
            or not all(math.isfinite(number) for number in packed)
        ):
            raise VectorStoreError("vectors file is malformed: its fields do not fit together")
        vectors = [packed[start : start + dimension] for start in range(0, len(packed), dimension)]
        return cls(embedder, dimension, fingerprint, list(keys), vectors)

    def save(self, path: Path) -> None:
        """Write the store to ``path`` through a temporary file, like the index."""
        payload = json.dumps(self.to_dict()).encode("ascii")
        path = path.resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        try:
            temporary.write_bytes(payload)
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    @classmethod
    def load(cls, path: Path) -> VectorStore:
        """Read a store written by :meth:`save`.

        Raises:
            FileNotFoundError: if ``path`` does not exist.
            VectorStoreError: if the file is not a valid vectors file.
        """
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError) as exc:
            raise VectorStoreError(f"vectors file is not valid JSON: {exc}") from exc
        return cls.from_dict(data)

    def fits(self, index: DocIndex) -> bool:
        """Whether the vectors were made from the chunks that ``index`` has now.

        The same files can give other chunks, for example with other JSON Lines
        fields, so the text of every chunk is compared too.
        """
        return self.fingerprint == index_fingerprint(index) and self.keys == [
            _key(embedding_text(chunk)) for chunk in index.chunks
        ]

    def check(self, index: DocIndex, embedder_name: str) -> None:
        """Make sure the vectors belong to ``index`` and were made by ``embedder_name``.

        Raises:
            VectorStoreError: naming what does not fit and how to rebuild.
        """
        if self.embedder != embedder_name:
            raise VectorStoreError(
                f"the vectors were made with the embedder {self.embedder!r}, not "
                f"{embedder_name!r}; search with the same embedder, or run "
                f"'docuquery index <dir> --embedder {embedder_name}' to make new vectors"
            )
        if not self.fits(index):
            raise VectorStoreError(
                "the vectors are out of date: the index was rebuilt after they were made; "
                f"run 'docuquery index <dir> --embedder {self.embedder}' to update them"
            )


@dataclass(frozen=True, slots=True)
class VectorUpdate:
    """Freshly built vectors and how many came from the embedder or the previous store."""

    store: VectorStore
    embedded: int
    reused: int


def build_vectors(
    index: DocIndex, embedder: Embedder, previous: VectorStore | None = None
) -> VectorUpdate:
    """Embed every chunk of ``index``, reusing vectors of ``previous`` for unchanged text.

    ``previous`` is used only if it was made by an embedder of the same name.

    Raises:
        EmbeddingError: if the embedder fails, returns the wrong number of
            vectors, vectors of different lengths, or a length that differs
            from the one stored in ``previous``.
    """
    known: dict[str, array[float]] = {}
    if previous is not None and previous.embedder == embedder.name:
        known = dict(zip(previous.keys, previous.vectors))
    texts = [embedding_text(chunk) for chunk in index.chunks]
    keys = [_key(text) for text in texts]
    missing = {key: text for key, text in zip(keys, texts) if key not in known}
    if missing:
        raw = embedder.embed(list(missing.values()))
        if not isinstance(raw, (list, tuple)) or len(raw) != len(missing):
            raise EmbeddingError(
                f"the embedder {embedder.name} returned {len(raw)} vectors for "
                f"{len(missing)} texts"
            )
        fresh = [_unit(vector, "a chunk") for vector in raw]
        dimensions = {len(vector) for vector in fresh}
        if len(dimensions) != 1:
            raise EmbeddingError(
                f"the embedder {embedder.name} returned vectors of different lengths: "
                f"{sorted(dimensions)}"
            )
        if known and previous is not None and dimensions != {previous.dimension}:
            raise EmbeddingError(
                f"the embedder {embedder.name} now returns vectors of length "
                f"{dimensions.pop()}, but the stored vectors have length {previous.dimension}; "
                "run 'docuquery index' with --rebuild to embed every chunk again"
            )
        known.update(zip(missing, fresh))
    vectors = [known[key] for key in keys]
    dimension = len(vectors[0]) if vectors else (previous.dimension if previous else 1)
    store = VectorStore(embedder.name, dimension, index_fingerprint(index), keys, vectors)
    reused = sum(1 for key in keys if key not in missing)
    return VectorUpdate(store, embedded=len(keys) - reused, reused=reused)


def fuse(
    bm25_rank: int | None, vector_rank: int | None, weight: float = DEFAULT_WEIGHT
) -> float:
    """Weighted reciprocal rank fusion of one chunk's two ranks, scaled to at most 1.

    ``(1 - weight) * (K + 1) / (K + bm25_rank) + weight * (K + 1) / (K + vector_rank)``
    with ``K = 60``. A missing rank adds nothing. A chunk that is first in both
    rankings scores 1.0.
    """
    score = 0.0
    if bm25_rank is not None:
        score += (1.0 - weight) * (RRF_K + 1) / (RRF_K + bm25_rank)
    if vector_rank is not None:
        score += weight * (RRF_K + 1) / (RRF_K + vector_rank)
    return score


def hybrid_search(
    index: DocIndex,
    store: VectorStore,
    embedder: Embedder,
    query: str,
    top_k: int = 4,
    *,
    sources: Sequence[str] = (),
    min_score: float | None = None,
    min_similarity: float | None = None,
    weight: float = DEFAULT_WEIGHT,
) -> list[RetrievedChunk]:
    """Return the ``top_k`` chunks by BM25 rank and vector rank combined.

    Both rankings are made over the chunks whose source matches ``sources``.
    ``min_score`` removes chunks from the BM25 ranking only and
    ``min_similarity`` (a cosine, -1 to 1) from the vector ranking only.
    Without ``min_similarity`` every chunk has a place in the vector ranking,
    so a hybrid search returns ``top_k`` chunks for any query, also one the
    documents have nothing to say about. The two ranks of a chunk are combined
    by :func:`fuse`; ``weight`` is the share of the vector ranking, so 0 gives
    the BM25 order and 1 the vector order. A chunk whose fused score is 0 is
    not returned.

    Raises:
        ValueError: if ``weight`` is not between 0 and 1.
        VectorStoreError: if ``store`` does not belong to ``index`` and ``embedder``.
        EmbeddingError: if the query cannot be embedded or its vector has
            another length than the stored ones.
    """
    if not (isinstance(weight, (int, float)) and 0.0 <= weight <= 1.0):
        raise ValueError("the hybrid weight must be a number between 0 and 1")
    store.check(index, embedder.name)
    if top_k <= 0:
        return []

    def wanted(doc_id: int) -> bool:
        source = index.chunks[doc_id].source
        return not sources or any(fnmatchcase(source, pattern) for pattern in sources)

    scores = index.bm25.scores(tokenize(query))
    lexical = [
        (doc_id, score)
        for doc_id, score in sorted(scores.items(), key=lambda item: (-item[1], item[0]))
        if (min_score is None or score >= min_score) and wanted(doc_id)
    ]
    bm25_ranks = {doc_id: rank for rank, (doc_id, _) in enumerate(lexical, start=1)}

    raw = embedder.embed([query])
    if not isinstance(raw, (list, tuple)) or len(raw) != 1:
        raise EmbeddingError(f"the embedder {embedder.name} did not return one vector for the query")
    query_vector = _unit(raw[0], "the query")
    if len(query_vector) != store.dimension:
        raise EmbeddingError(
            f"the embedder {embedder.name} returned a query vector of length "
            f"{len(query_vector)}, but the stored vectors have length {store.dimension}; "
            f"run 'docuquery index <dir> --embedder {store.embedder} --rebuild'"
        )
    similar = [
        (doc_id, sum(map(mul, query_vector, vector)))
        for doc_id, vector in enumerate(store.vectors)
        if wanted(doc_id)
    ]
    if min_similarity is not None:
        similar = [item for item in similar if item[1] >= min_similarity]
    similar.sort(key=lambda item: (-item[1], item[0]))
    vector_ranks = {doc_id: rank for rank, (doc_id, _) in enumerate(similar, start=1)}
    similarity = dict(similar)

    fused = [
        (fuse(bm25_ranks.get(doc_id), vector_ranks.get(doc_id), weight), doc_id)
        for doc_id in bm25_ranks.keys() | vector_ranks.keys()
    ]
    fused = [item for item in fused if item[0] > 0.0]
    fused.sort(key=lambda item: (-item[0], bm25_ranks.get(item[1], math.inf), item[1]))
    return [
        RetrievedChunk(
            chunk=index.chunks[doc_id],
            score=score,
            rank=rank,
            bm25_rank=bm25_ranks.get(doc_id),
            bm25_score=scores.get(doc_id) if doc_id in bm25_ranks else None,
            vector_rank=vector_ranks.get(doc_id),
            similarity=similarity.get(doc_id),
        )
        for rank, (score, doc_id) in enumerate(fused[:top_k], start=1)
    ]
