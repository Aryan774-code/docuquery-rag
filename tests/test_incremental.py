"""Incremental index updates."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from docuquery import index as index_module
from docuquery import index_documents
from docuquery.cli import main
from docuquery.index import DocIndex, IndexFormatError, build_index, update_index


def comparable(index: DocIndex) -> dict[str, Any]:
    """The serialised index without its timestamp."""
    data = index.to_dict()
    del data["built_at"]
    return data


@pytest.fixture
def chunked(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record the source of every file that is actually chunked."""
    calls: list[str] = []
    original = index_module.chunk_text

    def recording(text: str, source: str, **settings: int) -> Any:
        calls.append(source)
        return original(text, source, **settings)

    monkeypatch.setattr(index_module, "chunk_text", recording)
    return calls


def test_only_new_and_changed_files_are_chunked(docs_dir: Path, tmp_path: Path, chunked: list[str]):
    (docs_dir / "gone.txt").write_text("This file will be deleted.\n", encoding="utf-8")
    (docs_dir / "empty.txt").write_text("", encoding="utf-8")
    path = tmp_path / "index.json"
    build_index(docs_dir).save(path)

    (docs_dir / "garden.md").write_text("# Garden\n\nPlant garlic in autumn.\n", encoding="utf-8")
    (docs_dir / "gone.txt").unlink()
    (docs_dir / "a_new.md").write_text("Fresh mint grows quickly.\n", encoding="utf-8")
    chunked.clear()
    update = update_index(docs_dir, DocIndex.load(path))

    assert chunked == ["a_new.md", "garden.md"]
    assert update.reused
    assert update.added == ["a_new.md"]
    assert update.changed == ["garden.md"]
    assert update.removed == ["gone.txt"]
    assert update.unchanged == ["empty.txt", "kitchen/bread.txt"]
    assert comparable(update.index) == comparable(build_index(docs_dir))
    assert update.index.search("sunlight") == []
    assert update.index.search("garlic")[0].chunk.citation == "garden.md:1-3"


def test_same_size_edit_with_the_old_modification_time_is_noticed(docs_dir: Path):
    path = docs_dir / "kitchen" / "bread.txt"
    before = path.stat()
    previous = build_index(docs_dir)
    path.write_bytes(path.read_bytes().replace(b"forty", b"fifty"))
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert path.stat().st_size == before.st_size

    update = update_index(docs_dir, previous)
    assert update.changed == ["kitchen/bread.txt"]
    assert update.index.search("fifty")


def test_touching_a_file_does_not_make_it_stale(docs_dir: Path, chunked: list[str]):
    previous = build_index(docs_dir)
    os.utime(docs_dir / "garden.md", (1, 1))
    chunked.clear()
    assert update_index(docs_dir, previous).changed == []
    assert chunked == []


@pytest.mark.parametrize("settings", [(20, 5), (120, 10), (100, 30)])
def test_other_chunk_settings_are_never_mixed(
    docs_dir: Path, settings: tuple[int, int], chunked: list[str]
):
    previous = build_index(docs_dir)
    chunked.clear()
    update = update_index(docs_dir, previous, *settings)
    assert not update.reused
    assert chunked == ["garden.md", "kitchen/bread.txt"]
    assert comparable(update.index) == comparable(build_index(docs_dir, *settings))


def run_index(docs: Path, path: Path, *options: str) -> int:
    return main(["index", str(docs), "--index", str(path), *options])


def test_cli_reports_changes(docs_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    path = tmp_path / "index.json"
    assert run_index(docs_dir, path) == 0
    assert "Changes:" not in capsys.readouterr().out
    (docs_dir / "garden.md").unlink()
    assert run_index(docs_dir, path) == 0
    assert "Changes: 0 added, 0 changed, 1 removed, 1 unchanged." in capsys.readouterr().out


def test_cli_rebuild_ignores_the_existing_index(
    docs_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], chunked: list[str]
):
    path = tmp_path / "index.json"
    run_index(docs_dir, path)
    chunked.clear()
    assert run_index(docs_dir, path, "--rebuild") == 0
    assert chunked == ["garden.md", "kitchen/bread.txt"]


def test_cli_rebuilds_when_chunk_settings_change(
    docs_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    path = tmp_path / "index.json"
    run_index(docs_dir, path, "--chunk-size", "20", "--overlap", "5")
    capsys.readouterr()
    assert run_index(docs_dir, path, "--chunk-size", "120", "--overlap", "30") == 0
    assert "built with --chunk-size 20 --overlap 5. Rebuilding it." in capsys.readouterr().out
    assert comparable(DocIndex.load(path)) == comparable(build_index(docs_dir))


def settings_of(path: Path) -> tuple[int, int]:
    index = DocIndex.load(path)
    return index.chunk_size, index.overlap


def as_format(path: Path, version: int, **changes: Any) -> None:
    data = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({**data, "format_version": version, **changes}), encoding="utf-8")


KEPT = "Chunk settings, as in the existing index: --chunk-size 20 --overlap 5."


@pytest.mark.parametrize("old_format", [None, 3, 5])
@pytest.mark.parametrize("rebuild", [False, True])
def test_an_update_keeps_the_chunk_settings_of_the_index(
    docs_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str],
    old_format: int | None, rebuild: bool,
):
    """`docuquery index docs`, as `status` advises, went back to 120 and 30 without a word."""
    path = tmp_path / "index.json"
    run_index(docs_dir, path, "--chunk-size", "20", "--overlap", "5")
    if old_format is not None:
        as_format(path, old_format)
    before = path.read_bytes()
    capsys.readouterr()
    assert run_index(docs_dir, path, *(["--rebuild"] if rebuild else [])) == 0
    out = capsys.readouterr().out
    assert KEPT in out
    assert ("cannot be reused" in out) == (old_format is not None and not rebuild)
    assert comparable(DocIndex.load(path)) == comparable(
        build_index(docs_dir, chunk_size=20, overlap=5)
    )
    path.write_bytes(before)
    index_documents(docs_dir, path, rebuild=rebuild)
    assert settings_of(path) == (20, 5)


def test_an_update_with_kept_settings_reuses_the_chunks(
    docs_dir: Path, tmp_path: Path, chunked: list[str]
):
    path = tmp_path / "index.json"
    run_index(docs_dir, path, "--chunk-size", "20", "--overlap", "5")
    chunked.clear()
    assert run_index(docs_dir, path) == 0
    index_documents(docs_dir, path)
    assert chunked == []


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        (["--chunk-size", "50"], (50, 30)),  # the other one is the default, as before
        (["--overlap", "10"], (120, 10)),
        (["--chunk-size", "60", "--overlap", "7"], (60, 7)),
        (["--chunk-size", "120", "--overlap", "30"], (120, 30)),
    ],
)
def test_chunk_settings_that_are_given_win(
    docs_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str],
    given: list[str], expected: tuple[int, int],
):
    path = tmp_path / "index.json"
    run_index(docs_dir, path, "--chunk-size", "20", "--overlap", "5")
    capsys.readouterr()
    assert run_index(docs_dir, path, *given) == 0
    out = capsys.readouterr().out
    assert "built with --chunk-size 20 --overlap 5. Rebuilding it." in out
    assert "as in the existing index" not in out
    assert settings_of(path) == expected


def test_an_index_with_the_default_settings_is_updated_without_a_note(
    docs_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    path = tmp_path / "index.json"
    for _ in range(2):
        assert run_index(docs_dir, path) == 0
        assert "settings" not in capsys.readouterr().out
        assert settings_of(path) == (120, 30)


@pytest.mark.parametrize(
    "changes",
    [{"chunk_size": "x"}, {"overlap": None}, {"chunk_size": 5, "overlap": 9}, {"chunk_size": True}],
)
def test_old_chunk_settings_that_cannot_be_read_are_named(
    docs_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], changes: dict[str, Any]
):
    path = tmp_path / "index.json"
    run_index(docs_dir, path)
    as_format(path, 4, **changes)
    capsys.readouterr()
    assert run_index(docs_dir, path) == 0
    assert (
        "Its chunk settings cannot be read either; using the defaults, "
        "--chunk-size 120 --overlap 30." in capsys.readouterr().out
    )
    assert settings_of(path) == (120, 30)


def as_format_1(path: Path) -> None:
    data = json.loads(path.read_text(encoding="utf-8"))
    data["format_version"] = 1
    del data["files"]
    path.write_text(json.dumps(data), encoding="utf-8")


def as_truncated(path: Path) -> None:
    path.write_bytes(path.read_bytes()[:200])


def as_binary(path: Path) -> None:
    path.write_bytes(b"\xff\xfe\x00")


def test_cli_replaces_an_index_from_another_format_version(
    docs_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    path = tmp_path / "index.json"
    run_index(docs_dir, path)
    as_format_1(path)
    capsys.readouterr()

    assert main(["ask", "compost", "--index", str(path)]) == 2
    assert "run 'docuquery index <dir>' to rebuild it" in capsys.readouterr().err

    assert run_index(docs_dir, path) == 0
    assert "Existing index cannot be reused" in capsys.readouterr().out
    assert comparable(DocIndex.load(path)) == comparable(build_index(docs_dir))


def test_an_index_of_0_8_1_is_refused_and_rebuilt_with_its_settings(
    docs_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    (docs_dir / "log.jsonl").write_text('{"body": "The heron is back."}\n', encoding="utf-8")
    path = tmp_path / "index.json"
    fields = ["--jsonl-text-field", "body", "--jsonl-title-field", "name"]
    main(["index", str(docs_dir), "--index", str(path), "--chunk-size", "20", "--overlap", "5", *fields])
    expected = comparable(DocIndex.load(path))
    as_format(path, 6)
    capsys.readouterr()

    for command in (["ask", "heron"], ["search", "heron"], ["status"]):
        assert main([*command, "--index", str(path)]) == 2
        err = capsys.readouterr().err
        assert "unsupported index format 6" in err
        assert "run 'docuquery index <dir>' to rebuild it" in err

    assert main(["index", str(docs_dir), "--index", str(path)]) == 0
    out = capsys.readouterr().out
    assert KEPT in out and "JSON Lines fields, as in the existing index: text body; title name" in out
    assert comparable(DocIndex.load(path)) == expected


@pytest.mark.parametrize("damage", [as_truncated, as_binary])
def test_cli_replaces_a_damaged_index_only_with_force(
    docs_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], damage: Any
):
    path = tmp_path / "index.json"
    run_index(docs_dir, path)
    damage(path)
    damaged = path.read_bytes()
    capsys.readouterr()

    assert main(["ask", "compost", "--index", str(path)]) == 2
    assert "is not a docuquery index" in capsys.readouterr().err

    assert run_index(docs_dir, path) == 2
    assert "pass --force" in capsys.readouterr().err
    assert path.read_bytes() == damaged

    assert run_index(docs_dir, path, "--force") == 0
    assert "Existing index cannot be reused" in capsys.readouterr().out
    assert comparable(DocIndex.load(path)) == comparable(build_index(docs_dir))


def test_cli_keeps_the_index_when_no_documents_are_left(
    docs_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    path = tmp_path / "index.json"
    run_index(docs_dir, path)
    before = path.read_bytes()
    (docs_dir / "garden.md").unlink()
    (docs_dir / "kitchen" / "bread.txt").unlink()
    assert run_index(docs_dir, path) == 1
    assert "was not changed" in capsys.readouterr().err
    assert path.read_bytes() == before


def test_files_with_quotes_of_a_0_9_0_index_are_read_again(
    tmp_path: Path, chunked: list[str], capsys: pytest.CaptureFixture[str]
):
    """That version did not store where a chunk begins in a quoted line. The format is the same."""
    docs, path = tmp_path / "docs", tmp_path / "index.json"
    docs.mkdir()
    quote = "> The hall is old. It has been open\n> since\n> 1998. It is large."
    (docs / "quote.md").write_text(quote, encoding="utf-8")
    (docs / "plain.md").write_text("The pool is new. It is small.", encoding="utf-8")
    (docs / "mail.jsonl").write_text(json.dumps({"text": quote}), encoding="utf-8")
    main(["index", str(docs), "--index", str(path), "--chunk-size", "9", "--overlap", "0"])
    data = json.loads(path.read_text(encoding="utf-8"))
    assert [chunk["quote_depth"] for chunk in data["chunks"]].count(1) >= 2
    del data["quote_reader"]
    for chunk in data["chunks"]:
        del chunk["quote_depth"]
    path.write_text(json.dumps(data), encoding="utf-8")
    question = ["ask", "Since when has it been open?", "--index", str(path), "--source", "quote.md"]
    chunked.clear()
    capsys.readouterr()

    assert main(question) == 0  # it can still be read, with the old answer
    assert "It has been open since 1998. [1]" not in capsys.readouterr().out

    assert main(["index", str(docs), "--index", str(path)]) == 0
    assert "0 added, 0 changed, 0 removed, 3 unchanged" in capsys.readouterr().out
    assert chunked == ["quote.md"]  # plain.md is reused; this does not see .jsonl files
    assert comparable(DocIndex.load(path)) == comparable(build_index(docs, 9, 0))
    assert main(question) == 0
    assert "It has been open since 1998. [1]" in capsys.readouterr().out

    chunked.clear()
    main(["index", str(docs), "--index", str(path)])
    assert chunked == []


def test_a_negative_quote_depth_is_refused(docs_dir: Path):
    data = build_index(docs_dir).to_dict()
    data["chunks"][0]["quote_depth"] = -1
    with pytest.raises(IndexFormatError, match="quote_depth"):
        DocIndex.from_dict(data)
