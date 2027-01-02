"""The machine contract: what ``--json`` prints, where it prints it, and the exit codes.

``docs/integration.md`` documents these shapes; the tests here check real
output against them, so the page and the program cannot drift apart.
"""

from __future__ import annotations

import io
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from stubs import EmbeddingsStub

from docuquery import (
    SCHEMA_VERSION,
    answer_question,
    index_documents,
    search_documents,
)
from docuquery.cli import main
from docuquery.embeddings import vectors_path
from docuquery.index import DocIndex

ROOT = Path(__file__).resolve().parent.parent
INTEGRATION = (ROOT / "docs" / "integration.md").read_text(encoding="utf-8")

NUMBER = (int, float)
PASSAGE = {
    "rank": int,
    "score": NUMBER,
    "citation": str,
    "chunk_id": str,
    "source": str,
    "start_line": int,
    "end_line": int,
    "heading": str,
    "text": str,
}
HYBRID_PASSAGE = {
    **PASSAGE,
    "bm25_rank": (int, type(None)),
    "bm25_score": (int, float, type(None)),
    "vector_rank": (int, type(None)),
    "similarity": (int, float, type(None)),
}
SHAPES: dict[str, dict[str, Any]] = {
    "index": {
        "schema_version": int,
        "index": str,
        "root": str,
        "files": int,
        "chunks": int,
        "terms": int,
        "reused": bool,
        "added": list,
        "changed": list,
        "removed": list,
        "unchanged": int,
        "undecodable": list,
        "skipped": list,
        "partial": bool,
        "notes": list,
        "vectors": (dict, type(None)),
    },
    "status": {
        "schema_version": int,
        "index": str,
        "root": str,
        "built_at": str,
        "stale": bool,
        "changed": list,
        "added": list,
        "removed": list,
        "unchanged": int,
        "skipped": list,
    },
    "search": {"schema_version": int, "query": str, "mode": str, "results": list},
    "ask": {
        "schema_version": int,
        "question": str,
        "answer": str,
        "client": str,
        "truncated": bool,
        "stop_reason": (str, type(None)),
        "usage": (dict, type(None)),
        "mode": str,
        "sources": list,
        "cited": list,
    },
    "eval": {
        "schema_version": int,
        "mode": str,
        "top_k": int,
        "questions": int,
        "answerable": int,
        "recall_at_k": (int, float, type(None)),
        "recall_at": (dict, type(None)),
        "mrr": (int, float, type(None)),
        "no_answer": dict,
        "results": list,
    },
}
VECTORS = {"path": str, "embedder": str, "dimension": int, "embedded": int, "reused": int}
EVAL_RESULT = {
    "question": str,
    "expected": list,
    "retrieved": list,
    "first_rank": (int, type(None)),
    "recall": NUMBER,
    "reciprocal_rank": NUMBER,
}


def check_shape(data: Any, shape: dict[str, Any], optional: tuple[str, ...] = ()) -> None:
    """``data`` has exactly the keys of ``shape`` (plus any of ``optional``), with those types."""
    assert isinstance(data, dict)
    assert set(shape) <= set(data) <= set(shape) | set(optional), sorted(data)
    for key, kind in shape.items():
        assert isinstance(data[key], kind), f"{key}: {data[key]!r}"
        if kind is int or kind == (int, type(None)):
            assert not isinstance(data[key], bool), key


def section(command: str) -> str:
    """The part of docs/integration.md about ``docuquery <command> --json``."""
    parts = re.split(r"^### `docuquery (\w+)[^\n]*\n", INTEGRATION, flags=re.M)
    return dict(zip(parts[1::2], parts[2::2]))[command].split("\n## ")[0]


def check_documented(command: str, *objects: dict[str, Any]) -> None:
    """Every key of the real output is named in the page's section for the command."""
    text = section(command)
    for data in objects:
        for key in data:
            assert f"`{key}`" in text, f"docs/integration.md does not describe {key} of {command}"


def run_json(capsys: pytest.CaptureFixture[str], *argv: str, code: int = 0) -> Any:
    capsys.readouterr()
    assert main(list(argv)) == code
    captured = capsys.readouterr()
    return json.loads(captured.out)


@pytest.fixture
def index_path(docs_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Path:
    path = tmp_path / "out" / "index.json"
    assert main(["index", str(docs_dir), "--index", str(path)]) == 0
    capsys.readouterr()
    return path


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("DOCUQUERY_EMBEDDINGS_URL", "DOCUQUERY_EMBEDDINGS_API_KEY", "ANTHROPIC_API_KEY",
                 "ANTHROPIC_BASE_URL", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")


# --- shapes -------------------------------------------------------------------


def test_index_json(docs_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    path = tmp_path / "index.json"
    data = run_json(capsys, "index", str(docs_dir), "--index", str(path), "--json")
    check_shape(data, SHAPES["index"])
    check_documented("index", data)
    assert data["schema_version"] == SCHEMA_VERSION == 1
    assert data["index"] == path.as_posix() and data["root"] == docs_dir.as_posix()
    assert (data["files"], data["reused"], data["partial"]) == (2, False, False)
    assert data["added"] == ["garden.md", "kitchen/bread.txt"]
    assert data["vectors"] is None
    assert data["chunks"] == len(DocIndex.load(path).chunks)

    again = run_json(capsys, "index", str(docs_dir), "--index", str(path), "--json")
    assert (again["reused"], again["added"], again["unchanged"]) == (True, [], 2)


def test_status_json(docs_dir: Path, index_path: Path, capsys: pytest.CaptureFixture[str]):
    data = run_json(capsys, "status", "--index", str(index_path), "--json")
    check_shape(data, SHAPES["status"])
    check_documented("status", data)
    assert data["stale"] is False and data["unchanged"] == 2

    (docs_dir / "garden.md").write_text("# Garden\n\nAll new.\n", encoding="utf-8")
    stale = run_json(capsys, "status", "--index", str(index_path), "--json", code=1)
    assert stale["stale"] is True and stale["changed"] == ["garden.md"]


def test_search_json(index_path: Path, capsys: pytest.CaptureFixture[str]):
    data = run_json(capsys, "search", "tomato sunlight", "--index", str(index_path), "--json")
    check_shape(data, SHAPES["search"])
    check_documented("search", data, data["results"][0])
    assert data["mode"] == "bm25" and data["query"] == "tomato sunlight"
    for number, passage in enumerate(data["results"], start=1):
        check_shape(passage, PASSAGE)
        assert passage["rank"] == number
        assert passage["citation"] == (
            f"{passage['source']}:{passage['start_line']}-{passage['end_line']}"
        )
    scores = [passage["score"] for passage in data["results"]]
    assert scores == sorted(scores, reverse=True)
    assert data["results"][0]["source"] == "garden.md"

    empty = run_json(capsys, "search", "quantum", "--index", str(index_path), "--json")
    check_shape(empty, SHAPES["search"])
    assert empty["results"] == []


def test_ask_json(index_path: Path, capsys: pytest.CaptureFixture[str]):
    data = run_json(
        capsys, "ask", "How long do I bake the loaf?", "--index", str(index_path), "--json"
    )
    check_shape(data, SHAPES["ask"])
    check_documented("ask", data)
    assert data["client"] == "extractive" and data["mode"] == "bm25"
    assert data["usage"] is None and data["stop_reason"] is None
    for passage in data["sources"] + data["cited"]:
        check_shape(passage, PASSAGE)
    assert "forty minutes" in data["answer"]
    cited = {int(number) for number in re.findall(r"\[(\d+)\]", data["answer"])}
    assert cited and [passage["rank"] for passage in data["cited"]] == sorted(cited)
    assert all(passage in data["sources"] for passage in data["cited"])

    nothing = run_json(capsys, "ask", "quantum", "--index", str(index_path), "--json")
    check_shape(nothing, SHAPES["ask"])
    assert nothing["sources"] == [] and nothing["cited"] == []
    assert nothing["answer"] == "No indexed passage matches the question."


def test_eval_json(index_path: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    questions = tmp_path / "q.jsonl"
    questions.write_text(
        '{"question": "How much sunlight do tomatoes need?", "sources": ["garden.md"]}\n'
        '{"question": "quantum", "sources": [], "kind": "none"}\n',
        encoding="utf-8",
    )
    data = run_json(capsys, "eval", str(questions), "--index", str(index_path), "--json")
    check_shape(data, SHAPES["eval"], optional=("by_kind",))
    check_documented("eval", data, data["results"][0], data["results"][1], data["no_answer"])
    assert data["mode"] == "bm25" and data["questions"] == 2 and data["answerable"] == 1
    assert data["no_answer"] == {"questions": 1, "correct": 1}
    for result in data["results"]:
        check_shape(result, EVAL_RESULT, optional=("kind",))


def test_hybrid_json(docs_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    path = tmp_path / "index.json"
    with EmbeddingsStub() as stub:
        url = ["--embeddings-url", stub.url]
        built = run_json(capsys, "index", str(docs_dir), "--index", str(path),
                         "--embedder", "http:fake", *url, "--json")
        check_shape(built, SHAPES["index"])
        check_shape(built["vectors"], VECTORS)
        check_documented("index", built["vectors"])
        assert built["vectors"]["path"] == vectors_path(path).as_posix()
        assert built["vectors"]["embedder"] == "http:fake"

        found = run_json(capsys, "search", "loaf", "--index", str(path), "--hybrid", *url,
                         "--json")
        check_shape(found, SHAPES["search"])
        assert found["mode"] == "hybrid" and found["results"]
        for passage in found["results"]:
            check_shape(passage, HYBRID_PASSAGE)
        check_documented("search", found["results"][0])

        reply = run_json(capsys, "ask", "loaf", "--index", str(path), "--hybrid", *url, "--json")
        check_shape(reply, SHAPES["ask"])
        assert reply["mode"] == "hybrid"
        for passage in reply["sources"]:
            check_shape(passage, HYBRID_PASSAGE)


def test_the_python_entry_points_return_what_the_commands_print(
    docs_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    path = tmp_path / "index.json"
    built = index_documents(docs_dir, path)
    check_shape(built, SHAPES["index"])
    printed = run_json(capsys, "index", str(docs_dir), "--index", str(path), "--rebuild", "--json")
    assert built == printed

    assert search_documents(path, "tomato sunlight", top_k=2) == run_json(
        capsys, "search", "tomato sunlight", "--index", str(path), "--top-k", "2", "--json"
    )
    assert answer_question(str(path), "How long do I bake the loaf?", sources=["kitchen/*"]) == (
        run_json(capsys, "ask", "How long do I bake the loaf?", "--index", str(path),
                 "--source", "kitchen/*", "--json")
    )

    with pytest.raises(FileNotFoundError):
        search_documents(tmp_path / "missing.json", "tomato")
    with pytest.raises(NotADirectoryError):
        index_documents(tmp_path / "missing", path)
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(ValueError, match="no .txt or .md content"):
        index_documents(empty, tmp_path / "other.json")
    assert not (tmp_path / "other.json").exists()


def test_index_documents_replaces_only_an_index(docs_dir: Path, tmp_path: Path):
    """It replaced any file, also a document, where the command refuses."""
    document = next(docs_dir.rglob("*.md"))
    other = tmp_path / "package.json"
    other.write_text('{"name": "my-package"}', encoding="utf-8")
    new = docs_dir / "new.txt"
    before = document.read_bytes()

    for options in ({}, {"rebuild": True}):
        with pytest.raises(ValueError, match="is a document path inside"):
            index_documents(docs_dir, document, **options)
        with pytest.raises(ValueError, match="not a docuquery index; .* pass force=True"):
            index_documents(docs_dir, other, **options)
    for path in (document, new):
        with pytest.raises(ValueError, match="is a document path inside"):
            index_documents(docs_dir, path, force=True)
    assert document.read_bytes() == before and not new.exists()
    assert other.read_text(encoding="utf-8") == '{"name": "my-package"}'

    assert index_documents(docs_dir, other, force=True)["added"]
    assert index_documents(docs_dir, other)["reused"] is True


# --- stdout carries only JSON -------------------------------------------------


def test_progress_and_warnings_stay_out_of_json_output(
    docs_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    path = tmp_path / "index.json"
    assert main(["index", str(docs_dir), "--index", str(path)]) == 0
    (docs_dir / "latin.txt").write_bytes(b"The caf\xe9 opens at nine daily.\n")
    capsys.readouterr()
    assert main(["index", str(docs_dir), "--index", str(path), "--chunk-size", "50",
                 "--json"]) == 0
    captured = capsys.readouterr()
    data = json.loads(captured.out)
    assert data["undecodable"] == ["latin.txt"]
    assert "Existing index cannot be reused" in captured.err
    assert "warning: latin.txt is not valid UTF-8" in captured.err


def test_files_without_text_are_listed_under_notes_on_every_run(
    docs_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    (docs_dir / "app.html").write_text("<body><script>draw()</script></body>", encoding="utf-8")
    (docs_dir / "faq.jsonl").write_text('{"text": "Open daily."}\n{"q": "Where?"}\n', "utf-8")
    (docs_dir / "blank.html").write_text(" \n", encoding="utf-8")
    path = tmp_path / "index.json"
    results = []
    for _ in range(2):
        assert main(["index", str(docs_dir), "--index", str(path), "--json"]) == 0
        captured = capsys.readouterr()
        results.append(json.loads(captured.out))
        assert "warning: app.html: no visible text was found in it" in captured.err
        assert "blank.html" not in captured.err
    results.append(index_documents(docs_dir, path))
    assert results[0]["added"] and not results[1]["added"] and results[1]["reused"]
    for data in results:
        check_shape(data, SHAPES["index"])
        assert data["partial"] is False and data["skipped"] == []
        assert [item["file"] for item in data["notes"]] == ["app.html", "faq.jsonl"]
        assert all(set(item) == {"file", "note"} for item in data["notes"])
        assert data["notes"][1]["note"] == "1 of 2 lines have no text in the field 'text'"


@pytest.mark.parametrize(
    "argv",
    [
        ["search", "tomato", "--json"],
        ["ask", "tomato", "--json"],
        ["status", "--json"],
        ["eval", "questions.jsonl", "--json"],
        ["search", "tomato", "--json", "--top-k", "0"],
    ],
)
def test_errors_go_to_stderr_and_leave_stdout_empty(
    argv: list[str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    assert main([*argv, "--index", str(tmp_path / "missing.json")]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("error: ")


def test_json_is_ascii_when_stdout_is_not_utf8(
    docs_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """A pipe on Windows uses the ANSI code page; the reader usually expects UTF-8."""
    (docs_dir / "cafe.txt").write_text("The caf\u00e9 opens at nine daily.", encoding="utf-8")
    path = tmp_path / "i.json"
    assert main(["index", str(docs_dir), "--index", str(path)]) == 0
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="cp1252"))
    assert main(["ask", "opens", "--index", str(path), "--json"]) == 0
    sys.stdout.flush()
    assert raw.getvalue().isascii()
    assert "caf\u00e9" in json.loads(raw.getvalue().decode("utf-8"))["answer"]

    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="utf-8"))
    assert main(["ask", "opens", "--index", str(path), "--json"]) == 0
    sys.stdout.flush()
    assert "caf\u00e9".encode() in raw.getvalue()


def test_a_real_process_prints_only_json_on_stdout(docs_dir: Path, tmp_path: Path):
    path = tmp_path / "index.json"
    command = [sys.executable, "-m", "docuquery"]
    built = subprocess.run(
        [*command, "index", str(docs_dir), "--index", str(path), "--json"],
        capture_output=True, check=False, timeout=120,
    )
    assert built.returncode == 0, built.stderr
    assert json.loads(built.stdout.decode("utf-8"))["files"] == 2
    found = subprocess.run(
        [*command, "search", "tomato sunlight", "--index", str(path), "--json"],
        capture_output=True, check=False, timeout=120,
    )
    assert found.returncode == 0 and found.stderr == b""
    assert json.loads(found.stdout.decode("utf-8"))["results"][0]["source"] == "garden.md"
    missing = subprocess.run(
        [*command, "search", "tomato", "--index", str(tmp_path / "none.json"), "--json"],
        capture_output=True, check=False, timeout=120,
    )
    assert missing.returncode == 2 and missing.stdout == b""
    assert missing.stderr.startswith(b"error: ")


# --- exit codes -----------------------------------------------------------------


def test_exit_codes_are_the_documented_ones(
    docs_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
):
    for code in ("| 0 |", "| 1 |", "| 2 |", "| 3 |"):
        assert code in INTEGRATION
    path = tmp_path / "index.json"
    # 0: success, also with nothing found.
    assert main(["index", str(docs_dir), "--index", str(path)]) == 0
    assert main(["search", "quantum", "--index", str(path), "--json"]) == 0
    # 2: bad usage (the argument parser, and option values).
    with pytest.raises(SystemExit) as usage:
        main(["search"])
    assert usage.value.code == 2
    with pytest.raises(SystemExit) as unknown:
        main(["search", "x", "--no-such-option"])
    assert unknown.value.code == 2
    assert main(["search", "x", "--index", str(path), "--top-k", "0"]) == 2
    # 2: input error (no index, no folder, unreadable question file).
    assert main(["search", "x", "--index", str(tmp_path / "missing.json")]) == 2
    assert main(["index", str(tmp_path / "missing"), "--index", str(path)]) == 2
    assert main(["eval", str(tmp_path / "missing.jsonl"), "--index", str(path)]) == 2
    # 1: the command ran and the outcome is negative.
    empty = tmp_path / "empty"
    empty.mkdir()
    assert main(["index", str(empty), "--index", str(tmp_path / "e.json")]) == 1
    assert main(["ask", "tomato", "--index", str(path), "--llm", "anthropic"]) == 1
    (docs_dir / "new.txt").write_text("A new note.\n", encoding="utf-8")
    assert main(["status", "--index", str(path)]) == 1
    capsys.readouterr()

    # 3: partial result. The index was written, without the file that could not be read.
    read_bytes = Path.read_bytes

    def deny_garden(self: Path) -> bytes:
        if self.name == "garden.md":
            raise PermissionError(13, "Permission denied", str(self))
        return read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", deny_garden)
    partial = tmp_path / "partial.json"
    assert main(["index", str(docs_dir), "--index", str(partial), "--json"]) == 3
    captured = capsys.readouterr()
    monkeypatch.undo()
    data = json.loads(captured.out)
    assert data["partial"] is True
    assert data["skipped"] == [
        {"file": "garden.md", "reason": "it cannot be read (Permission denied)"}
    ]
    assert "garden.md" not in DocIndex.load(partial).files
    check_documented("index", data["skipped"][0])


def test_a_folder_that_cannot_be_listed_is_in_skipped(
    docs_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
):
    path = tmp_path / "index.json"
    assert main(["index", str(docs_dir), "--index", str(path)]) == 0
    scandir = os.scandir

    def deny_kitchen(folder="."):
        if isinstance(folder, (str, os.PathLike)) and Path(folder).name == "kitchen":
            raise PermissionError(13, "Permission denied", str(folder))
        return scandir(folder)

    monkeypatch.setattr(os, "scandir", deny_kitchen)
    capsys.readouterr()
    skipped = [{"file": "kitchen", "reason": "the folder cannot be listed (Permission denied)"}]
    assert main(["status", str(docs_dir), "--index", str(path), "--json"]) == 1
    status = json.loads(capsys.readouterr().out)
    assert (status["skipped"], status["removed"]) == (skipped, ["kitchen/bread.txt"])
    assert main(["index", str(docs_dir), "--index", str(path), "--json"]) == 3
    update = json.loads(capsys.readouterr().out)
    assert (update["skipped"], update["partial"]) == (skipped, True)
    assert update["removed"] == ["kitchen/bread.txt"]


def test_cited_holds_only_the_passages_that_were_quoted(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "limits.md").write_text(
        "# Limits\n\nThe upload limit is 40 megabytes per file [2].\n", encoding="utf-8"
    )
    (docs / "garden.md").write_text("# Upload\n\nWhich photos can I upload?\n", encoding="utf-8")
    path = tmp_path / "index.json"
    assert main(["index", str(docs), "--index", str(path)]) == 0
    capsys.readouterr()
    question = "What is the upload limit per file?"
    assert main(["ask", question, "--index", str(path), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["answer"] == "The upload limit is 40 megabytes per file [2]. [1]"
    assert [passage["source"] for passage in data["sources"]] == ["limits.md", "garden.md"]
    assert data["cited"] == data["sources"][:1]
