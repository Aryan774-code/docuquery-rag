"""Hybrid search: embedders, stored vectors and rank fusion.

Every vector in this file comes from ``stubs.fake_vector``, a hash of the
words in a text, either directly or through a stub server on 127.0.0.1. No
model is loaded or downloaded, and the numbers say nothing about how well a
real embedding model retrieves.
"""

from __future__ import annotations

import base64
import json
import math
import socket
import sys
from array import array
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from stubs import EmbeddingsStub, FakeEmbedder, fake_vector

from docuquery import index_documents, search_documents
from docuquery.api import load_vectors
from docuquery.embeddings import (
    RRF_K,
    VECTORS_FORMAT_VERSION,
    Embedder,
    EmbeddingError,
    HttpEmbedder,
    SentenceTransformerEmbedder,
    VectorStore,
    VectorStoreError,
    build_vectors,
    embedding_text,
    embeddings_endpoint,
    fuse,
    hybrid_search,
    index_fingerprint,
    make_embedder,
    vectors_path,
)
from docuquery.index import DocIndex, build_index

KEY = "embed-test-0000-not-a-real-key"

CORPUS = {
    "bikes.md": (
        "# Workshop\n\n"
        "The bike workshop opens on Saturday mornings.\n"
        "Bring your own bike lock and a spare tube.\n"
    ),
    "bread.md": (
        "# Kitchen\n\n"
        "Sourdough bread needs a starter fed with flour and water.\n"
        "Bake it at 230 degrees for forty minutes.\n"
    ),
    "pool.txt": (
        "The swimming pool is closed for cleaning on Mondays.\n"
        "Children under eight need an adult in the water with them.\n"
    ),
    "garden.txt": "Compost should be turned once a week so that it stays aerated.\n",
}


@pytest.fixture
def corpus(tmp_path: Path) -> Path:
    root = tmp_path / "corpus"
    for name, text in CORPUS.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    return root


@pytest.fixture
def index(corpus: Path) -> DocIndex:
    return build_index(corpus)


@pytest.fixture(autouse=True)
def no_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy",
                 "all_proxy", "DOCUQUERY_EMBEDDINGS_URL", "DOCUQUERY_EMBEDDINGS_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")


def closed_port_url() -> str:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{probe.getsockname()[1]}"


# --- the HTTP back end --------------------------------------------------------


@pytest.mark.parametrize(
    ("given", "endpoint"),
    [
        ("http://127.0.0.1:11434", "http://127.0.0.1:11434/v1/embeddings"),
        ("http://127.0.0.1:11434/", "http://127.0.0.1:11434/v1/embeddings"),
        ("http://127.0.0.1:11434/v1", "http://127.0.0.1:11434/v1/embeddings"),
        ("http://127.0.0.1:11434/v1/", "http://127.0.0.1:11434/v1/embeddings"),
        ("http://127.0.0.1:11434/v1/embeddings", "http://127.0.0.1:11434/v1/embeddings"),
        ("https://example.test/api/embeddings", "https://example.test/api/embeddings"),
        ("https://example.test/proxy", "https://example.test/proxy/v1/embeddings"),
    ],
)
def test_the_embeddings_address_is_completed(given: str, endpoint: str):
    assert embeddings_endpoint(given) == endpoint


@pytest.mark.parametrize("bad", ["127.0.0.1:11434", "file:///etc/passwd", "http://u:p@host/v1"])
def test_a_bad_embeddings_address_is_refused(bad: str):
    with pytest.raises(ValueError, match="the embeddings address"):
        HttpEmbedder(bad, "m")


def test_http_embedder_posts_the_openai_shape_and_restores_the_order():
    texts = ["the bike workshop", "sourdough bread", "swimming pool", "compost", "bike lock"]
    with EmbeddingsStub() as stub:
        embedder = HttpEmbedder(stub.url, "fake-model", batch_size=2)
        vectors = embedder.embed(texts)
    assert isinstance(embedder, Embedder)
    assert embedder.name == "http:fake-model"
    assert vectors == [fake_vector(text) for text in texts]
    assert [request["path"] for request in stub.requests] == ["/v1/embeddings"] * 3
    assert [request["body"] for request in stub.requests] == [
        {"model": "fake-model", "input": texts[0:2]},
        {"model": "fake-model", "input": texts[2:4]},
        {"model": "fake-model", "input": texts[4:5]},
    ]
    assert stub.keys_seen() == []


def test_http_embedder_sends_the_key_as_a_bearer_token_to_that_address_only():
    with EmbeddingsStub() as configured, EmbeddingsStub() as elsewhere:
        HttpEmbedder(configured.url, "m", api_key=KEY).embed(["one"])
        assert configured.keys_seen() == [f"Bearer {KEY}"]

        configured.status = 307
        configured.reply_headers = {"Location": f"{elsewhere.url}/v1/embeddings"}
        with pytest.raises(EmbeddingError, match="answered HTTP 307"):
            HttpEmbedder(configured.url, "m", api_key=KEY).embed(["two"])
        assert elsewhere.requests == []


def test_http_errors_name_the_server_and_never_the_key():
    with EmbeddingsStub() as stub:
        stub.status = 401
        stub.reply = {"error": {"message": f"bad token {KEY}\nsecond line"}}
        with pytest.raises(EmbeddingError) as error:
            HttpEmbedder(stub.url, "m", api_key=KEY).embed(["one"])
    message = str(error.value)
    assert f"{stub.url}/v1/embeddings answered HTTP 401" in message
    assert KEY not in message and "***" in message
    assert "\n" not in message


@pytest.mark.parametrize("padding", [0, 240, 255, 265, 290, 299, 300])
def test_a_key_at_the_edge_of_what_an_error_shows_is_not_cut_in_half(padding: int):
    """The reply was cut to 300 characters first, and half a key was not recognised."""
    with EmbeddingsStub() as stub:
        stub.status = 401
        stub.reply = ("x" * padding + KEY + " is not known").encode()
        with pytest.raises(EmbeddingError) as error:
            HttpEmbedder(stub.url, "m", api_key=KEY).embed(["one"])
    shown = str(error.value).partition("answered HTTP 401: ")[2]
    assert shown == ("x" * padding + "*** is not known")[:300].strip()


@pytest.mark.parametrize("left", range(1, len(KEY)))
def test_a_key_at_the_end_of_what_is_read_is_left_out(left: int):
    """Only 2000 bytes are read. White space is collapsed, so the last of them can be shown."""
    with EmbeddingsStub() as stub:
        stub.status = 401
        stub.reply = ("bad token" + " " * (1991 - left) + KEY).encode()
        with pytest.raises(EmbeddingError) as error:
            HttpEmbedder(stub.url, "m", api_key=KEY).embed(["one"])
    assert str(error.value).endswith("answered HTTP 401: bad token")


def test_an_unreachable_server_is_an_embedding_error():
    url = closed_port_url()
    with pytest.raises(EmbeddingError, match="could not be reached"):
        HttpEmbedder(url, "m", timeout=2).embed(["one"])


@pytest.mark.parametrize(
    ("reply", "message"),
    [
        (b"<html>not json</html>", "did not answer with JSON"),
        ({"data": []}, "returned 0 vectors for 1 texts"),
        ({"nothing": True}, "returned no vectors for 1 texts"),
        ([1, 2], "returned no vectors for 1 texts"),
        ({"data": [{"index": 0}]}, "without a list of numbers"),
        ({"data": [{"index": 0, "embedding": ["a", "b"]}]}, "without a list of numbers"),
        ({"data": ["text"]}, "without a list of numbers"),
    ],
)
def test_replies_that_are_not_embeddings_are_refused(reply: Any, message: str):
    with EmbeddingsStub() as stub:
        stub.reply = reply
        with pytest.raises(EmbeddingError, match=message):
            HttpEmbedder(stub.url, "m").embed(["one"])


def test_a_reply_without_index_fields_is_taken_in_the_order_given():
    with EmbeddingsStub() as stub:
        stub.reply = {"data": [{"embedding": [1, 0]}, {"embedding": [0, 1]}]}
        assert HttpEmbedder(stub.url, "m").embed(["a", "b"]) == [[1.0, 0.0], [0.0, 1.0]]


def test_embedder_settings_are_checked():
    with pytest.raises(ValueError, match="model name is empty"):
        HttpEmbedder("http://127.0.0.1:1", "  ")
    with pytest.raises(ValueError, match="batch_size"):
        HttpEmbedder("http://127.0.0.1:1", "m", batch_size=0)


# --- the optional local back end ---------------------------------------------


def test_sentence_transformers_is_only_needed_when_asked_for(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setitem(sys.modules, "sentence_transformers", None)
    with pytest.raises(EmbeddingError, match=r'pip install "docuquery-rag\[embeddings\]"'):
        SentenceTransformerEmbedder("any-model")
    with pytest.raises(EmbeddingError):
        make_embedder("sentence-transformers:any-model")


def test_sentence_transformers_back_end_with_a_fake_module(monkeypatch: pytest.MonkeyPatch):
    loaded: list[str] = []

    class FakeModel:
        def __init__(self, name: str) -> None:
            if name == "broken":
                raise OSError("no such model")
            loaded.append(name)

        def encode(self, texts: list[str]) -> list[list[float]]:
            if texts == ["explode"]:
                raise RuntimeError("out of memory")
            return [fake_vector(text, 8) for text in texts]

    module = ModuleType("sentence_transformers")
    module.SentenceTransformer = FakeModel  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "sentence_transformers", module)

    embedder = make_embedder("sentence-transformers:tiny")
    assert embedder.name == "sentence-transformers:tiny"
    assert loaded == ["tiny"]
    assert embedder.embed(["bike lock"]) == [fake_vector("bike lock", 8)]
    with pytest.raises(EmbeddingError, match="embedding failed: RuntimeError"):
        embedder.embed(["explode"])
    with pytest.raises(EmbeddingError, match="'broken' could not be loaded"):
        make_embedder("sentence-transformers:broken")
    with pytest.raises(ValueError, match="model name is empty"):
        make_embedder("sentence-transformers: ")


def test_make_embedder_explains_what_it_needs():
    with pytest.raises(ValueError, match="unknown embedder 'word2vec'"):
        make_embedder("word2vec")
    with pytest.raises(ValueError, match="--embeddings-url or set DOCUQUERY_EMBEDDINGS_URL"):
        make_embedder("http:model")
    assert make_embedder("http:model", url="http://127.0.0.1:9").name == "http:model"


# --- stored vectors -----------------------------------------------------------


def test_vectors_are_unit_length_and_survive_a_save_and_load(index: DocIndex, tmp_path: Path):
    update = build_vectors(index, FakeEmbedder())
    store = update.store
    assert (update.embedded, update.reused) == (len(index.chunks), 0)
    assert store.embedder == "fake:hash16" and store.dimension == 16
    assert len(store.vectors) == len(index.chunks)
    for vector in store.vectors:
        assert math.isclose(math.sqrt(sum(x * x for x in vector)), 1.0, rel_tol=1e-5)

    path = tmp_path / "deep" / "index.vectors.json"
    store.save(path)
    loaded = VectorStore.load(path)
    assert loaded.embedder == store.embedder
    assert loaded.fingerprint == store.fingerprint == index_fingerprint(index)
    assert loaded.keys == store.keys
    assert [list(vector) for vector in loaded.vectors] == [list(vector) for vector in store.vectors]
    assert list(path.parent.iterdir()) == [path]
    raw = json.loads(path.read_text(encoding="ascii"))
    assert raw["vectors_format"] == VECTORS_FORMAT_VERSION and raw["count"] == len(index.chunks)


def test_vectors_path_sits_beside_the_index():
    assert vectors_path(Path("a/index.json")) == Path("a/index.vectors.json")
    assert vectors_path(Path("a/index")) == Path("a/index.vectors.json")


def test_the_heading_is_embedded_with_the_text(index: DocIndex):
    chunk = next(chunk for chunk in index.chunks if chunk.source == "bikes.md")
    assert embedding_text(chunk).startswith("Workshop\n")
    plain = next(chunk for chunk in index.chunks if chunk.source == "pool.txt")
    assert embedding_text(plain) == plain.text


def _nan_data(data: dict[str, Any]) -> str:
    packed = array("f", [float("nan")] * (data["count"] * data["dimension"]))
    return base64.b64encode(packed.tobytes()).decode("ascii")


def _stored(index: DocIndex) -> dict[str, Any]:
    return build_vectors(index, FakeEmbedder()).store.to_dict()


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda data: data.pop("vectors_format"), "no vectors_format"),
        (lambda data: data.update(vectors_format=99), "unsupported vectors format 99"),
        (lambda data: data.pop("embedder"), "malformed"),
        (lambda data: data.update(data="not base64!"), "malformed"),
        (lambda data: data.update(dimension=5), "do not fit together"),
        (lambda data: data.update(dimension=0), "do not fit together"),
        (lambda data: data.update(dimension=True), "do not fit together"),
        (lambda data: data.update(count=1), "do not fit together"),
        (lambda data: data.update(keys=[1] * len(data["keys"])), "do not fit together"),
        (lambda data: data.update(embedder=5), "do not fit together"),
        (lambda data: data.update(data=_nan_data(data)), "do not fit together"),
    ],
)
def test_a_damaged_vectors_file_is_refused(index: DocIndex, change: Any, message: str):
    data = _stored(index)
    change(data)
    with pytest.raises(VectorStoreError, match=message):
        VectorStore.from_dict(data)


def test_a_vectors_file_that_is_not_json_is_refused(tmp_path: Path):
    path = tmp_path / "v.json"
    path.write_bytes(b"\xff\xfe not json")
    with pytest.raises(VectorStoreError, match="not valid JSON"):
        VectorStore.load(path)
    path.write_text("[]", encoding="utf-8")
    with pytest.raises(VectorStoreError, match="no vectors_format"):
        VectorStore.load(path)
    with pytest.raises(FileNotFoundError):
        VectorStore.load(tmp_path / "missing.json")


def test_vectors_of_unchanged_chunks_are_reused(corpus: Path):
    first = build_vectors(build_index(corpus), FakeEmbedder())
    (corpus / "garden.txt").write_text("Water the tomato plants early.\n", encoding="utf-8")
    (corpus / "new.txt").write_text("A brand new note about kites.\n", encoding="utf-8")
    changed = build_index(corpus)

    embedder = FakeEmbedder()
    second = build_vectors(changed, embedder, first.store)
    assert second.embedded == 2 and second.reused == len(changed.chunks) - 2
    assert len(embedder.texts) == 2
    assert second.store.fingerprint == index_fingerprint(changed) != first.store.fingerprint
    fresh = build_vectors(changed, FakeEmbedder())
    assert [list(v) for v in second.store.vectors] == [list(v) for v in fresh.store.vectors]

    other = FakeEmbedder(name="fake:other")
    third = build_vectors(changed, other, first.store)
    assert third.reused == 0 and len(other.texts) == len(changed.chunks)


class _Returns:
    """An embedder that returns whatever it was given."""

    name = "fake:hash16"

    def __init__(self, result: Any) -> None:
        self.result = result

    def embed(self, texts: Any) -> Any:
        return self.result(texts) if callable(self.result) else self.result


@pytest.mark.parametrize(
    ("result", "message"),
    [
        (lambda texts: [[1.0, 0.0]] * (len(texts) - 1), "vectors for"),
        (lambda texts: [[1.0, 0.0]] + [[1.0, 0.0, 0.0]] * (len(texts) - 1), "different lengths"),
        (lambda texts: [[float("nan"), 0.0]] * len(texts), "NaN or infinity"),
        (lambda texts: [[]] * len(texts), "an empty vector"),
        (lambda texts: [["x"]] * len(texts), "not a vector"),
        (lambda texts: [None] * len(texts), "not a vector"),
    ],
)
def test_bad_vectors_from_an_embedder_are_refused(index: DocIndex, result: Any, message: str):
    with pytest.raises(EmbeddingError, match=message):
        build_vectors(index, _Returns(result))


def test_a_changed_vector_length_asks_for_a_rebuild(corpus: Path):
    first = build_vectors(build_index(corpus), FakeEmbedder())
    (corpus / "new.txt").write_text("A brand new note about kites.\n", encoding="utf-8")
    with pytest.raises(EmbeddingError, match="now returns vectors of length 8.*--rebuild"):
        build_vectors(build_index(corpus), FakeEmbedder(dimension=8), first.store)


def test_a_zero_vector_is_kept_and_matches_nothing(index: DocIndex):
    store = build_vectors(index, _Returns(lambda texts: [[0.0, 0.0]] * len(texts))).store
    hits = hybrid_search(index, store, _Returns([[1.0, 0.0]]), "zzz", weight=1.0)
    assert all(hit.similarity == 0.0 for hit in hits)


# --- fusion ---------------------------------------------------------------------


def test_fuse_is_weighted_reciprocal_rank_fusion_scaled_to_one():
    assert fuse(1, 1) == pytest.approx(1.0)
    assert fuse(1, 1, 0.2) == pytest.approx(1.0)
    assert fuse(1, None) == pytest.approx(0.5)
    assert fuse(None, 1, 0.25) == pytest.approx(0.25)
    assert fuse(3, 7, 0.4) == pytest.approx(
        0.6 * (RRF_K + 1) / (RRF_K + 3) + 0.4 * (RRF_K + 1) / (RRF_K + 7)
    )
    assert fuse(None, None) == 0.0
    assert fuse(2, 5) > fuse(3, 5) > fuse(3, 6)


QUERIES = ["bike lock", "bread", "swimming pool children", "compost week", "bicycle", "zzz"]


@pytest.mark.parametrize("query", QUERIES)
def test_weight_zero_gives_the_bm25_order(index: DocIndex, query: str):
    store = build_vectors(index, FakeEmbedder()).store
    plain = index.search(query, top_k=3)
    hybrid = hybrid_search(index, store, FakeEmbedder(), query, top_k=3, weight=0.0)
    assert [hit.chunk.id for hit in hybrid] == [hit.chunk.id for hit in plain]
    assert [hit.bm25_score for hit in hybrid] == [hit.score for hit in plain]
    assert [hit.rank for hit in hybrid] == list(range(1, len(plain) + 1))


@pytest.mark.parametrize("query", QUERIES)
def test_weight_one_gives_the_vector_order(index: DocIndex, query: str):
    store = build_vectors(index, FakeEmbedder()).store
    hits = hybrid_search(index, store, FakeEmbedder(), query, top_k=10, weight=1.0)
    assert [hit.vector_rank for hit in hits] == list(range(1, len(hits) + 1))
    similarities = [hit.similarity for hit in hits]
    assert similarities == sorted(similarities, reverse=True)
    assert len(hits) == len(index.chunks)


def test_hybrid_finds_a_passage_that_shares_no_word_with_the_query(index: DocIndex):
    """The mechanism works; the fake embedder knows that a bicycle is a bike."""
    assert index.search("bicycle") == []
    store = build_vectors(index, FakeEmbedder()).store
    hits = hybrid_search(index, store, FakeEmbedder(), "bicycle", top_k=2)
    assert hits[0].chunk.source == "bikes.md"
    assert hits[0].bm25_rank is None and hits[0].bm25_score is None
    assert hits[0].vector_rank == 1
    assert hits[0].score == pytest.approx(fuse(None, 1))
    assert hits[0].hybrid
    assert set(hits[0].to_dict()) >= {"bm25_rank", "bm25_score", "vector_rank", "similarity"}


def test_a_chunk_found_by_both_rankings_beats_one_found_by_either(index: DocIndex):
    store = build_vectors(index, FakeEmbedder()).store
    hits = hybrid_search(index, store, FakeEmbedder(), "bike lock", top_k=4)
    assert hits[0].chunk.source == "bikes.md"
    assert hits[0].bm25_rank == 1 and hits[0].vector_rank == 1
    assert hits[0].score == pytest.approx(1.0)
    assert [hit.score for hit in hits] == sorted((hit.score for hit in hits), reverse=True)


def test_filters_apply_to_the_ranking_they_belong_to(index: DocIndex):
    store = build_vectors(index, FakeEmbedder()).store
    embedder = FakeEmbedder()

    only_text = hybrid_search(index, store, embedder, "bike lock", top_k=10, sources=["*.txt"])
    assert only_text and all(hit.chunk.source.endswith(".txt") for hit in only_text)

    strict = hybrid_search(index, store, embedder, "bike lock", top_k=10, min_similarity=0.99)
    assert all(hit.vector_rank is None for hit in strict)
    assert [hit.chunk.id for hit in strict] == [hit.chunk.id for hit in index.search("bike lock")]

    no_lexical = hybrid_search(index, store, embedder, "bike lock", top_k=10, min_score=1e9)
    assert no_lexical and all(hit.bm25_rank is None for hit in no_lexical)

    nothing = hybrid_search(
        index, store, embedder, "bike lock", top_k=10, min_score=1e9, min_similarity=0.999
    )
    assert nothing == []
    assert hybrid_search(index, store, embedder, "bike lock", top_k=0) == []


def test_without_a_threshold_every_chunk_has_a_vector_rank(index: DocIndex):
    store = build_vectors(index, FakeEmbedder()).store
    hits = hybrid_search(index, store, FakeEmbedder(), "zzz", top_k=100)
    assert len(hits) == len(index.chunks)
    assert sorted(hit.vector_rank for hit in hits) == list(range(1, len(hits) + 1))


def test_vectors_that_do_not_fit_are_a_clear_error(corpus: Path, index: DocIndex):
    store = build_vectors(index, FakeEmbedder()).store

    with pytest.raises(VectorStoreError, match="made with the embedder 'fake:hash16', not 'x:y'"):
        hybrid_search(index, store, FakeEmbedder(name="x:y"), "bike")

    with pytest.raises(EmbeddingError, match="query vector of length 8.*have length 16"):
        hybrid_search(index, store, FakeEmbedder(dimension=8), "bike")

    with pytest.raises(EmbeddingError, match="did not return one vector"):
        hybrid_search(index, store, _Returns([]), "bike")

    (corpus / "new.txt").write_text("A brand new note about kites.\n", encoding="utf-8")
    with pytest.raises(VectorStoreError, match="out of date.*--embedder fake:hash16"):
        hybrid_search(build_index(corpus), store, FakeEmbedder(), "bike")


@pytest.mark.parametrize("weight", [-0.1, 1.5, float("nan"), "0.5"])
def test_the_weight_must_be_between_zero_and_one(index: DocIndex, weight: Any):
    store = build_vectors(index, FakeEmbedder()).store
    with pytest.raises(ValueError, match="between 0 and 1"):
        hybrid_search(index, store, FakeEmbedder(), "bike", weight=weight)


# --- the Python entry points --------------------------------------------------


def test_index_and_search_documents_with_an_embedder(corpus: Path, tmp_path: Path):
    target = tmp_path / "index.json"
    built = index_documents(corpus, target, embedder=FakeEmbedder())
    assert built["vectors"] == {
        "path": vectors_path(target).as_posix(),
        "embedder": "fake:hash16",
        "dimension": 16,
        "embedded": built["chunks"],
        "reused": 0,
    }
    again = index_documents(corpus, target, embedder=FakeEmbedder())
    assert again["vectors"]["embedded"] == 0 and again["vectors"]["reused"] == built["chunks"]
    rebuilt = index_documents(corpus, target, embedder=FakeEmbedder(), rebuild=True)
    assert rebuilt["vectors"]["reused"] == 0

    plain = search_documents(target, "bicycle")
    assert plain["mode"] == "bm25" and plain["results"] == []
    hybrid = search_documents(target, "bicycle", embedder=FakeEmbedder(), top_k=1)
    assert hybrid["mode"] == "hybrid"
    assert hybrid["results"][0]["source"] == "bikes.md"

    with pytest.raises(VectorStoreError, match="not 'fake:other'"):
        search_documents(target, "bicycle", embedder=FakeEmbedder(name="fake:other"))
    with pytest.raises(ValueError, match="between 0 and 1"):
        search_documents(target, "bicycle", embedder=FakeEmbedder(), weight=2)


def test_an_embedder_failure_leaves_the_old_index_in_place(corpus: Path, tmp_path: Path):
    target = tmp_path / "index.json"
    index_documents(corpus, target)
    before = target.read_bytes()
    (corpus / "new.txt").write_text("A brand new note about kites.\n", encoding="utf-8")
    with pytest.raises(EmbeddingError):
        index_documents(corpus, target, embedder=_Returns([]))
    assert target.read_bytes() == before
    assert not vectors_path(target).exists()


def test_load_vectors_says_how_to_make_them(corpus: Path, tmp_path: Path):
    target = tmp_path / "index.json"
    index_documents(corpus, target)
    index = DocIndex.load(target)
    with pytest.raises(VectorStoreError, match="no vectors at .*index.vectors.json; run"):
        load_vectors(target, index)
    vectors_path(target).write_text("{}", encoding="utf-8")
    with pytest.raises(VectorStoreError, match="index.vectors.json: not a docuquery vectors"):
        load_vectors(target, index, "http:m")


def test_a_server_that_does_not_speak_http_is_an_embedding_error():
    """http.client raises its own error type for this, which is not an OSError."""
    import threading

    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)

    def answer_with_nonsense() -> None:
        connection, _ = listener.accept()
        with connection:
            connection.recv(65536)
            connection.sendall(b"this is not HTTP\r\n\r\n")

    thread = threading.Thread(target=answer_with_nonsense, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{listener.getsockname()[1]}"
        with pytest.raises(EmbeddingError, match="could not be reached"):
            HttpEmbedder(url, "m", timeout=5).embed(["one"])
    finally:
        thread.join(timeout=5)
        listener.close()
