"""``--embedder`` and ``--hybrid`` on the command line, against a stub on 127.0.0.1.

The stub's vectors are a hash of the words in a text (``stubs.fake_vector``).
These tests show that the options do what the reference says. They do not
show how well a real embedding model retrieves.
"""

from __future__ import annotations

import json
import socket
from pathlib import Path

import pytest
from stubs import EmbeddingsStub

from docuquery.cli import main
from docuquery.embeddings import VectorStore, vectors_path

KEY = "embed-test-0000-not-a-real-key"


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("DOCUQUERY_EMBEDDINGS_URL", "DOCUQUERY_EMBEDDINGS_API_KEY", "HTTP_PROXY",
                 "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")


@pytest.fixture
def stub():
    with EmbeddingsStub() as server:
        yield server


@pytest.fixture
def index_path(tmp_path: Path) -> Path:
    return tmp_path / "out" / "index.json"


def build(docs_dir: Path, index_path: Path, stub: EmbeddingsStub, *extra: str) -> int:
    return main(["index", str(docs_dir), "--index", str(index_path),
                 "--embedder", "http:fake", "--embeddings-url", stub.url, *extra])


def texts_sent(stub: EmbeddingsStub) -> int:
    return sum(len(request["body"]["input"]) for request in stub.requests)


def test_index_with_an_embedder_writes_vectors_beside_the_index(
    docs_dir: Path, index_path: Path, stub: EmbeddingsStub, capsys: pytest.CaptureFixture[str]
):
    assert build(docs_dir, index_path, stub) == 0
    out = capsys.readouterr().out
    store = VectorStore.load(vectors_path(index_path))
    assert store.embedder == "http:fake" and store.dimension == 16
    assert texts_sent(stub) == len(store.vectors) > 0
    assert (
        f"Vectors written to {vectors_path(index_path).as_posix()} "
        f"(http:fake, 16 dimensions, {len(store.vectors)} embedded, 0 reused)"
    ) in out
    assert sorted(path.name for path in index_path.parent.iterdir()) == [
        "index.json", "index.vectors.json"
    ]


def test_nothing_is_embedded_and_no_server_is_called_without_the_options(
    docs_dir: Path, index_path: Path, stub: EmbeddingsStub, capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
):
    """Hybrid search is off by default, also when the environment names a server."""
    monkeypatch.setenv("DOCUQUERY_EMBEDDINGS_URL", stub.url)
    monkeypatch.setenv("DOCUQUERY_EMBEDDINGS_API_KEY", KEY)
    assert main(["index", str(docs_dir), "--index", str(index_path)]) == 0
    assert main(["search", "tomato", "--index", str(index_path), "--json"]) == 0
    assert main(["ask", "tomato", "--index", str(index_path)]) == 0
    assert stub.requests == []
    assert not vectors_path(index_path).exists()
    assert "Vectors" not in capsys.readouterr().out


def test_hybrid_search_finds_what_bm25_misses_and_bm25_is_unchanged(
    docs_dir: Path, index_path: Path, stub: EmbeddingsStub, capsys: pytest.CaptureFixture[str]
):
    assert build(docs_dir, index_path, stub) == 0
    capsys.readouterr()
    base = ["search", "loaf baking", "--index", str(index_path), "--source", "garden*", "--json"]
    assert main(base) == 0
    plain = json.loads(capsys.readouterr().out)
    assert plain["mode"] == "bm25" and plain["results"] == []

    before = len(stub.requests)
    assert main([*base, "--hybrid", "--embeddings-url", stub.url]) == 0
    hybrid = json.loads(capsys.readouterr().out)
    assert hybrid["mode"] == "hybrid"
    assert hybrid["results"] and all(hit["source"] == "garden.md" for hit in hybrid["results"])
    assert hybrid["results"][0]["bm25_rank"] is None
    assert hybrid["results"][0]["vector_rank"] == 1
    assert len(stub.requests) == before + 1
    assert stub.requests[-1]["body"] == {"model": "fake", "input": ["loaf baking"]}


def test_weight_zero_prints_the_bm25_order(
    docs_dir: Path, index_path: Path, stub: EmbeddingsStub, capsys: pytest.CaptureFixture[str]
):
    assert build(docs_dir, index_path, stub) == 0
    capsys.readouterr()
    base = ["search", "tomato water bread", "--index", str(index_path), "--json"]
    assert main(base) == 0
    plain = json.loads(capsys.readouterr().out)["results"]
    assert main([*base, "--hybrid", "--hybrid-weight", "0", "--embeddings-url", stub.url]) == 0
    hybrid = json.loads(capsys.readouterr().out)["results"]
    assert [hit["chunk_id"] for hit in hybrid] == [hit["chunk_id"] for hit in plain]
    assert [hit["bm25_score"] for hit in hybrid] == [hit["score"] for hit in plain]


def test_the_address_and_key_come_from_the_environment_and_the_key_is_not_stored(
    docs_dir: Path, index_path: Path, stub: EmbeddingsStub, capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("DOCUQUERY_EMBEDDINGS_URL", stub.url)
    monkeypatch.setenv("DOCUQUERY_EMBEDDINGS_API_KEY", KEY)
    assert main(["index", str(docs_dir), "--index", str(index_path), "--embedder", "http:fake",
                 "--json"]) == 0
    assert main(["search", "loaf", "--index", str(index_path), "--hybrid", "--json"]) == 0
    captured = capsys.readouterr()
    assert set(stub.keys_seen()) == {f"Bearer {KEY}"}
    for path in index_path.parent.iterdir():
        assert KEY not in path.read_text(encoding="utf-8")
        assert stub.url not in path.read_text(encoding="utf-8")
    assert KEY not in captured.out + captured.err

    stub.status = 500
    stub.reply = {"error": f"token {KEY} rejected"}
    assert main(["search", "loaf", "--index", str(index_path), "--hybrid"]) == 1
    err = capsys.readouterr().err
    assert "answered HTTP 500" in err and KEY not in err


def test_a_second_run_only_embeds_what_changed(
    docs_dir: Path, index_path: Path, stub: EmbeddingsStub, capsys: pytest.CaptureFixture[str]
):
    assert build(docs_dir, index_path, stub) == 0
    first = texts_sent(stub)
    assert build(docs_dir, index_path, stub) == 0
    assert texts_sent(stub) == first
    assert f"0 embedded, {first} reused" in capsys.readouterr().out

    (docs_dir / "kites.txt").write_text("Kites fly best in a steady wind.\n", encoding="utf-8")
    assert build(docs_dir, index_path, stub) == 0
    assert texts_sent(stub) == first + 1
    assert build(docs_dir, index_path, stub, "--rebuild") == 0
    assert texts_sent(stub) == 2 * (first + 1) + 0
    capsys.readouterr()


def test_hybrid_without_vectors_says_how_to_make_them(
    docs_dir: Path, index_path: Path, stub: EmbeddingsStub, capsys: pytest.CaptureFixture[str]
):
    assert main(["index", str(docs_dir), "--index", str(index_path)]) == 0
    capsys.readouterr()
    code = main(["search", "loaf", "--index", str(index_path), "--hybrid", "--json",
                 "--embeddings-url", stub.url])
    captured = capsys.readouterr()
    assert code == 2 and captured.out == ""
    assert "no vectors at" in captured.err
    assert "run 'docuquery index <dir> --embedder <name>' first" in captured.err
    assert stub.requests == []


def test_vectors_from_before_a_reindex_are_refused_with_a_rebuild_message(
    docs_dir: Path, index_path: Path, stub: EmbeddingsStub, capsys: pytest.CaptureFixture[str]
):
    assert build(docs_dir, index_path, stub) == 0
    # Indexing again without the embedder leaves the vectors alone while nothing changed...
    assert main(["index", str(docs_dir), "--index", str(index_path)]) == 0
    assert "warning" not in capsys.readouterr().err
    assert main(["search", "loaf", "--index", str(index_path), "--hybrid",
                 "--embeddings-url", stub.url]) == 0
    # ...and warns once a document did.
    (docs_dir / "kites.txt").write_text("Kites fly best in a steady wind.\n", encoding="utf-8")
    assert main(["index", str(docs_dir), "--index", str(index_path)]) == 0
    err = capsys.readouterr().err
    assert "no longer match the index" in err and "--embedder http:fake" in err

    code = main(["search", "loaf", "--index", str(index_path), "--hybrid",
                 "--embeddings-url", stub.url])
    err = capsys.readouterr().err
    assert code == 2
    assert "the vectors are out of date" in err
    assert "run 'docuquery index <dir> --embedder http:fake' to update them" in err
    # Plain search still works.
    assert main(["search", "loaf", "--index", str(index_path)]) == 0


def test_vectors_of_other_json_lines_fields_are_refused(
    tmp_path: Path, index_path: Path, stub: EmbeddingsStub, capsys: pytest.CaptureFixture[str]
):
    """The files are the same and the number of chunks too, but not their text."""
    docs = tmp_path / "records"
    docs.mkdir()
    record = {"text": "refund billing invoice", "summary": "login password reset"}
    (docs / "tickets.jsonl").write_text(json.dumps(record) + "\n", encoding="utf-8")
    assert build(docs, index_path, stub) == 0
    search = ["search", "password", "--index", str(index_path), "--hybrid",
              "--embeddings-url", stub.url]
    assert main(search) == 0
    capsys.readouterr()

    fields = ["--jsonl-text-field", "summary"]
    assert main(["index", str(docs), "--index", str(index_path), *fields]) == 0
    assert "no longer match the index" in capsys.readouterr().err
    assert main(search) == 2
    assert "the vectors are out of date" in capsys.readouterr().err
    assert build(docs, index_path, stub) == 0
    assert main(search) == 0


def test_another_embedder_or_vector_length_is_a_clear_error(
    docs_dir: Path, index_path: Path, stub: EmbeddingsStub, capsys: pytest.CaptureFixture[str]
):
    assert build(docs_dir, index_path, stub) == 0
    capsys.readouterr()
    query = ["search", "loaf", "--index", str(index_path), "--hybrid", "--embeddings-url", stub.url]
    assert main([*query, "--embedder", "http:other"]) == 2
    assert "made with the embedder 'http:fake', not 'http:other'" in capsys.readouterr().err

    stub.dimension = 8
    assert main(query) == 1
    err = capsys.readouterr().err
    assert "query vector of length 8" in err and "stored vectors have length 16" in err

    (docs_dir / "kites.txt").write_text("Kites fly best in a steady wind.\n", encoding="utf-8")
    before = index_path.read_bytes()
    assert build(docs_dir, index_path, stub) == 1
    err = capsys.readouterr().err
    assert "now returns vectors of length 8" in err and "--rebuild" in err
    assert "Nothing was written." in err
    assert index_path.read_bytes() == before
    assert build(docs_dir, index_path, stub, "--rebuild") == 0
    assert VectorStore.load(vectors_path(index_path)).dimension == 8


def test_a_damaged_vectors_file_is_reported_and_rebuilt_by_index(
    docs_dir: Path, index_path: Path, stub: EmbeddingsStub, capsys: pytest.CaptureFixture[str]
):
    assert build(docs_dir, index_path, stub) == 0
    vectors_path(index_path).write_text('{"vectors_format": 99}', encoding="utf-8")
    capsys.readouterr()
    assert main(["search", "loaf", "--index", str(index_path), "--hybrid",
                 "--embeddings-url", stub.url]) == 2
    err = capsys.readouterr().err
    assert "unsupported vectors format 99" in err and "to rebuild it" in err
    assert build(docs_dir, index_path, stub) == 0
    assert VectorStore.load(vectors_path(index_path)).embedder == "http:fake"


def test_a_server_that_is_down_fails_cleanly_and_writes_nothing(
    docs_dir: Path, index_path: Path, capsys: pytest.CaptureFixture[str]
):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{probe.getsockname()[1]}"
    code = main(["index", str(docs_dir), "--index", str(index_path), "--embedder", "http:fake",
                 "--embeddings-url", url, "--json"])
    captured = capsys.readouterr()
    assert code == 1 and captured.out == ""
    assert "could not be reached" in captured.err and "Nothing was written." in captured.err
    assert not index_path.exists() and not vectors_path(index_path).exists()


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        (["--hybrid-weight", "0.3"], "--hybrid-weight only has an effect together with --hybrid"),
        (["--min-similarity", "0.2"], "--min-similarity only has an effect together with"),
        (["--embedder", "http:fake"], "--embedder only has an effect together with --hybrid"),
        (["--embeddings-url", "http://127.0.0.1:9"], "--embeddings-url only has an effect"),
        (["--hybrid", "--hybrid-weight", "1.5"], "--hybrid-weight must be a number between 0"),
        (["--hybrid", "--hybrid-weight", "nan"], "--hybrid-weight must be a number between 0"),
        (["--hybrid", "--min-similarity", "nan"], "--min-similarity must be a number"),
    ],
)
def test_hybrid_options_that_would_do_nothing_are_refused(
    extra: list[str], message: str, docs_dir: Path, index_path: Path, stub: EmbeddingsStub,
    capsys: pytest.CaptureFixture[str],
):
    assert build(docs_dir, index_path, stub) == 0
    capsys.readouterr()
    for command in (["search", "loaf"], ["ask", "loaf"]):
        assert main([*command, "--index", str(index_path), *extra]) == 2
        assert message in capsys.readouterr().err


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        (["--embeddings-url", "http://127.0.0.1:9"], "--embeddings-url needs --embedder"),
        (["--embedder", "word2vec"], "unknown embedder 'word2vec'"),
        (["--embedder", "http:fake"], "pass --embeddings-url or set DOCUQUERY_EMBEDDINGS_URL"),
        (["--embedder", "http:fake", "--embeddings-url", "ftp://x"], "must be an http://"),
    ],
)
def test_index_refuses_embedder_options_it_cannot_use(
    extra: list[str], message: str, docs_dir: Path, index_path: Path,
    capsys: pytest.CaptureFixture[str],
):
    assert main(["index", str(docs_dir), "--index", str(index_path), *extra]) == 2
    assert message in capsys.readouterr().err
    assert not index_path.exists()


def test_min_similarity_and_min_score_work_from_the_command_line(
    docs_dir: Path, index_path: Path, stub: EmbeddingsStub, capsys: pytest.CaptureFixture[str]
):
    assert build(docs_dir, index_path, stub) == 0
    capsys.readouterr()
    assert main(["search", "tomato", "--index", str(index_path), "--hybrid", "--json",
                 "--embeddings-url", stub.url, "--min-similarity", "0.999",
                 "--min-score", "1000"]) == 0
    assert json.loads(capsys.readouterr().out)["results"] == []


def test_ask_and_eval_use_the_hybrid_search(
    docs_dir: Path, index_path: Path, tmp_path: Path, stub: EmbeddingsStub,
    capsys: pytest.CaptureFixture[str],
):
    assert build(docs_dir, index_path, stub) == 0
    capsys.readouterr()
    url = ["--embeddings-url", stub.url]
    assert main(["ask", "How long do I bake the loaf?", "--index", str(index_path),
                 "--hybrid", *url]) == 0
    assert "forty minutes" in capsys.readouterr().out

    questions = tmp_path / "q.jsonl"
    # "loaf" is not in the garden notes; the stub's vectors still rank every chunk.
    questions.write_text(
        '{"question": "loaf", "sources": ["kitchen/bread.txt"]}\n'
        '{"question": "qqq zzz", "sources": ["garden.md"]}\n',
        encoding="utf-8",
    )
    assert main(["eval", str(questions), "--index", str(index_path), "--json"]) == 0
    plain = json.loads(capsys.readouterr().out)
    assert plain["mode"] == "bm25" and plain["results"][1]["retrieved"] == []
    assert main(["eval", str(questions), "--index", str(index_path), "--json", "--hybrid",
                 *url, "--top-k", "10"]) == 0
    hybrid = json.loads(capsys.readouterr().out)
    assert hybrid["mode"] == "hybrid"
    assert "garden.md" in hybrid["results"][1]["retrieved"]

    stub.status = 503
    assert main(["eval", str(questions), "--index", str(index_path), "--hybrid", *url]) == 1
    assert main(["ask", "loaf", "--index", str(index_path), "--hybrid", *url]) == 1
    assert capsys.readouterr().err.count("answered HTTP 503") == 2
    assert main(["eval", str(questions), "--index", str(index_path), "--hybrid-weight", "1"]) == 2


def test_a_missing_local_model_package_is_reported_at_search_time(
    docs_dir: Path, index_path: Path, capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
):
    """Vectors made by the optional package cannot be searched without it; say so."""
    import sys
    from types import ModuleType

    from stubs import fake_vector

    class FakeModel:
        def __init__(self, name: str) -> None:
            self.name = name

        def encode(self, texts: list[str]) -> list[list[float]]:
            return [fake_vector(text) for text in texts]

    module = ModuleType("sentence_transformers")
    module.SentenceTransformer = FakeModel  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "sentence_transformers", module)
    assert main(["index", str(docs_dir), "--index", str(index_path),
                 "--embedder", "sentence-transformers:tiny"]) == 0
    assert "(sentence-transformers:tiny, 16 dimensions" in capsys.readouterr().out
    assert main(["search", "loaf", "--index", str(index_path), "--hybrid", "--json"]) == 0
    found = json.loads(capsys.readouterr().out)
    assert found["mode"] == "hybrid"

    monkeypatch.setitem(sys.modules, "sentence_transformers", None)
    assert main(["search", "loaf", "--index", str(index_path), "--hybrid"]) == 1
    assert 'pip install "docuquery-rag[embeddings]"' in capsys.readouterr().err
    assert main(["index", str(docs_dir), "--index", str(index_path),
                 "--embedder", "sentence-transformers:tiny"]) == 1
    assert "Nothing was written." in capsys.readouterr().err
