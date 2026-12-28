import json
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
