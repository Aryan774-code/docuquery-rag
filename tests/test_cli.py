import io
import json
import sys
from pathlib import Path

import pytest

from docuquery.cli import main


@pytest.fixture
def index_path(docs_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Path:
    path = tmp_path / "out" / "index.json"
    assert main(["index", str(docs_dir), "--index", str(path)]) == 0
    capsys.readouterr()
    return path


def test_index_command_writes_the_index(
    docs_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    path = tmp_path / "index.json"
    assert main(["index", str(docs_dir), "--index", str(path)]) == 0
    out = capsys.readouterr().out
    assert "Indexed 2 files" in out
    assert path.is_file()


def test_index_command_fails_on_missing_directory(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    code = main(["index", str(tmp_path / "missing"), "--index", str(tmp_path / "i.json")])
    assert code == 2
    assert "not a directory" in capsys.readouterr().err


def test_index_command_fails_on_empty_directory(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    empty = tmp_path / "empty"
    empty.mkdir()
    assert main(["index", str(empty), "--index", str(tmp_path / "i.json")]) == 1
    assert "no .txt or .md content" in capsys.readouterr().err


def test_index_command_rejects_bad_overlap(
    docs_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    code = main(["index", str(docs_dir), "--index", str(tmp_path / "i.json"),
                 "--chunk-size", "10", "--overlap", "10"])
    assert code == 2
    assert "overlap" in capsys.readouterr().err


def test_ask_command_prints_answer_and_sources(
    index_path: Path, capsys: pytest.CaptureFixture[str]
):
    assert main(["ask", "How long do I bake the loaf?", "--index", str(index_path)]) == 0
    out = capsys.readouterr().out
    assert "Answer (extractive):" in out
    assert "forty minutes" in out
    assert "[1] kitchen/bread.txt:" in out


def test_ask_command_json_output(index_path: Path, capsys: pytest.CaptureFixture[str]):
    assert main(["ask", "compost", "--index", str(index_path), "--json", "--top-k", "1"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["client"] == "extractive"
    assert len(payload["sources"]) == 1
    assert payload["sources"][0]["citation"].startswith("garden.md:")


def test_ask_command_without_index_explains_what_to_do(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    assert main(["ask", "anything", "--index", str(tmp_path / "missing.json")]) == 2
    assert "run 'docuquery index <dir>' first" in capsys.readouterr().err


def test_ask_command_rejects_non_positive_top_k(
    index_path: Path, capsys: pytest.CaptureFixture[str]
):
    assert main(["ask", "compost", "--index", str(index_path), "--top-k", "0"]) == 2
    assert "--top-k" in capsys.readouterr().err


def test_ask_command_anthropic_without_key_fails_cleanly(
    index_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert main(["ask", "compost", "--index", str(index_path), "--llm", "anthropic"]) == 1
    assert "ANTHROPIC_API_KEY is not set" in capsys.readouterr().err


def test_search_command_lists_ranked_chunks(index_path: Path, capsys: pytest.CaptureFixture[str]):
    assert main(["search", "compost", "--index", str(index_path)]) == 0
    out = capsys.readouterr().out
    assert out.startswith("Query: compost\n\n[1] garden.md:6-8  (score ")
    assert "Garden notes > Compost" in out
    assert "Answer" not in out


def test_search_command_json_output(index_path: Path, capsys: pytest.CaptureFixture[str]):
    assert main(["search", "bread garden", "--index", str(index_path), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["query"] == "bread garden"
    results = payload["results"]
    assert [result["rank"] for result in results] == list(range(1, len(results) + 1))
    assert [result["score"] for result in results] == sorted(
        (result["score"] for result in results), reverse=True
    )
    assert results[0].keys() == {
        "rank", "score", "citation", "chunk_id", "source", "start_line", "end_line", "heading",
        "text",
    }
    assert main(["search", "bread garden", "--index", str(index_path), "--top-k", "1"]) == 0
    assert "[2]" not in capsys.readouterr().out


@pytest.mark.parametrize("query", ["quantum", "the of and", ""])
def test_search_command_without_matches(
    index_path: Path, capsys: pytest.CaptureFixture[str], query: str
):
    assert main(["search", query, "--index", str(index_path)]) == 0
    assert "No indexed passage matches the query." in capsys.readouterr().out
    assert main(["search", query, "--index", str(index_path), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["results"] == []


def test_search_command_reports_bad_input(
    index_path: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    assert main(["search", "x", "--index", str(tmp_path / "missing.json")]) == 2
    assert "run 'docuquery index <dir>' first" in capsys.readouterr().err
    assert main(["search", "x", "--index", str(index_path), "--top-k", "-1"]) == 2
    assert "--top-k" in capsys.readouterr().err


def test_index_path_that_is_a_directory_is_a_clean_error(
    docs_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    folder = tmp_path / "folder"
    folder.mkdir()
    assert main(["ask", "x", "--index", str(folder)]) == 2
    assert main(["index", str(docs_dir), "--index", str(folder)]) == 2
    assert main(["index", str(docs_dir), "--index", str(folder), "--rebuild"]) == 2
    assert capsys.readouterr().err.count("error: ") == 3
    assert list(folder.iterdir()) == []


def test_index_command_does_not_overwrite_a_document(
    docs_dir: Path, capsys: pytest.CaptureFixture[str]
):
    document = docs_dir / "garden.md"
    before = document.read_bytes()
    assert main(["index", str(docs_dir), "--index", str(document)]) == 2
    assert "is a document path" in capsys.readouterr().err
    assert document.read_bytes() == before


def test_unreadable_document_is_a_clean_error(
    docs_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
):
    def deny(self: Path) -> bytes:
        raise PermissionError(13, "Permission denied", str(self))

    monkeypatch.setattr(Path, "read_bytes", deny)
    path = tmp_path / "index.json"
    assert main(["index", str(docs_dir), "--index", str(path)]) == 2
    assert "garden.md" in capsys.readouterr().err
    assert not path.exists()


def test_index_command_warns_about_files_that_are_not_utf8(
    docs_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    (docs_dir / "latin.txt").write_bytes(b"The caf\xe9 opens at nine.")
    for _ in range(2):  # the warning is repeated when the file is reused
        assert main(["index", str(docs_dir), "--index", str(tmp_path / "i.json")]) == 0
        assert "warning: latin.txt is not valid UTF-8" in capsys.readouterr().err


def test_json_output_survives_a_limited_console_encoding(
    docs_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    (docs_dir / "cafe.txt").write_text("The caf\u00e9 opens at nine daily.", encoding="utf-8")
    path = tmp_path / "i.json"
    assert main(["index", str(docs_dir), "--index", str(path)]) == 0
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="ascii"))
    assert main(["ask", "opens", "--index", str(path), "--json"]) == 0
    sys.stdout.flush()
    assert "caf\u00e9" in json.loads(raw.getvalue())["answer"]
