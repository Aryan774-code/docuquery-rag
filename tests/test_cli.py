import io
import json
import os
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from docuquery.cli import escape_control, format_answer, format_hits, main
from docuquery.index import DocIndex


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


def test_unreadable_documents_are_skipped_with_a_warning(
    docs_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
):
    read_bytes = Path.read_bytes

    def deny_garden(self: Path) -> bytes:
        if self.name == "garden.md":
            raise PermissionError(13, "Permission denied", str(self))
        return read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", deny_garden)
    path = tmp_path / "index.json"
    # 3 is the "partial result" exit code: the index was written without the skipped file.
    assert main(["index", str(docs_dir), "--index", str(path)]) == 3
    captured = capsys.readouterr()
    assert "warning: skipped garden.md: it cannot be read (Permission denied)" in captured.err
    assert "Indexed 1 files" in captured.out
    monkeypatch.undo()
    assert set(DocIndex.load(path).files) == {"kitchen/bread.txt"}


def deny_listing(monkeypatch: pytest.MonkeyPatch, folder: str) -> None:
    """Make the folder called ``folder`` one that cannot be listed."""
    scandir = os.scandir

    def deny(path="."):
        if isinstance(path, (str, os.PathLike)) and Path(path).name == folder:
            raise PermissionError(13, "Permission denied", str(path))
        return scandir(path)

    monkeypatch.setattr(os, "scandir", deny)


def test_a_folder_that_cannot_be_listed_is_treated_like_an_unreadable_file(
    docs_dir: Path, index_path: Path, capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
):
    deny_listing(monkeypatch, "kitchen")
    warning = "warning: skipped kitchen: the folder cannot be listed (Permission denied)\n"
    assert main(["status", str(docs_dir), "--index", str(index_path)]) == 1
    captured = capsys.readouterr()
    assert captured.err == warning
    assert "Removed (1):\n  kitchen/bread.txt" in captured.out
    assert "That also drops 1 indexed files that could not be read" in captured.out

    assert main(["index", str(docs_dir), "--index", str(index_path)]) == 3
    captured = capsys.readouterr()
    assert captured.err == warning
    assert "0 added, 0 changed, 1 removed, 1 unchanged" in captured.out
    assert set(DocIndex.load(index_path).files) == {"garden.md"}
    # Nothing of the folder is in the index any more, so the update loses nothing.
    assert main(["status", str(docs_dir), "--index", str(index_path)]) == 0
    assert capsys.readouterr().err == warning


def test_an_index_is_kept_when_the_document_folder_itself_cannot_be_listed(
    docs_dir: Path, index_path: Path, capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
):
    before = index_path.read_bytes()
    deny_listing(monkeypatch, docs_dir.name)
    assert main(["index", str(docs_dir), "--index", str(index_path)]) == 1
    assert "skipped .: the folder cannot be listed" in capsys.readouterr().err
    assert index_path.read_bytes() == before
    assert main(["status", str(docs_dir), "--index", str(index_path)]) == 1
    assert "That also drops 2 indexed files" in capsys.readouterr().out


def test_hidden_folders_are_not_listed_at_all(
    docs_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
):
    deny_listing(monkeypatch, ".hidden")
    assert main(["index", str(docs_dir), "--index", str(tmp_path / "index.json")]) == 0
    assert capsys.readouterr().err == ""


def test_status_does_not_speak_of_unreadable_files_when_one_was_deleted(
    docs_dir: Path, index_path: Path, capsys: pytest.CaptureFixture[str]
):
    (docs_dir / "garden.md").unlink()
    assert main(["status", str(docs_dir), "--index", str(index_path)]) == 1
    assert "could not be read" not in capsys.readouterr().out


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permissions")
@pytest.mark.parametrize("mode", [0o000, 0o444])  # not listed; listed but not entered
def test_a_folder_without_permissions_is_reported(
    docs_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], mode: int
):
    folder = docs_dir / "kitchen"
    folder.chmod(mode)
    try:
        if os.access(folder, os.X_OK):
            pytest.skip("this user may read everything")
        code = main(["index", str(docs_dir), "--index", str(tmp_path / "index.json")])
    finally:
        folder.chmod(0o755)
    assert code == 3
    assert "warning: skipped kitchen" in capsys.readouterr().err


def test_nothing_is_written_when_every_document_is_unreadable(
    docs_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
):
    def deny(self: Path) -> bytes:
        raise PermissionError(13, "Permission denied", str(self))

    monkeypatch.setattr(Path, "read_bytes", deny)
    path = tmp_path / "index.json"
    assert main(["index", str(docs_dir), "--index", str(path)]) == 1
    err = capsys.readouterr().err
    assert "skipped garden.md" in err and "skipped kitchen/bread.txt" in err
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


# --- index: overwriting, links -------------------------------------------------


@pytest.mark.parametrize(
    "content",
    [b'{"name": "my-package", "version": "1.0.0"}', b"plain notes, not JSON", b"", b"[1, 2]"],
)
def test_index_command_does_not_replace_a_file_that_is_not_an_index(
    docs_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], content: bytes
):
    target = tmp_path / "package.json"
    target.write_bytes(content)
    for extra in ([], ["--rebuild"]):
        assert main(["index", str(docs_dir), "--index", str(target), *extra]) == 2
        err = capsys.readouterr().err
        assert "is not a docuquery index" in err and "--force" in err
        assert target.read_bytes() == content


def test_index_command_replaces_any_file_with_force(
    docs_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    target = tmp_path / "package.json"
    target.write_text('{"name": "my-package"}', encoding="utf-8")
    assert main(["index", str(docs_dir), "--index", str(target), "--force"]) == 0
    assert len(DocIndex.load(target).files) == 2


def test_index_command_updates_an_existing_index_without_force(
    index_path: Path, docs_dir: Path, capsys: pytest.CaptureFixture[str]
):
    assert main(["index", str(docs_dir), "--index", str(index_path)]) == 0
    assert main(["index", str(docs_dir), "--index", str(index_path), "--rebuild"]) == 0


def _symlink(link: Path, target: Path, *, directory: bool = False) -> None:
    try:
        link.symlink_to(target, target_is_directory=directory)
    except (OSError, NotImplementedError):
        pytest.skip("symbolic links cannot be created here")


def test_links_out_of_the_document_folder_are_skipped_with_a_warning(
    docs_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    outside = tmp_path / "private"
    (outside / "folder").mkdir(parents=True)
    (outside / "secret.md").write_text("The vault password is tomato-pie.\n", encoding="utf-8")
    (outside / "folder" / "deep.md").write_text("Buried tomato treasure.\n", encoding="utf-8")
    _symlink(docs_dir / "leak.md", outside / "secret.md")
    _symlink(docs_dir / "linked", outside / "folder", directory=True)
    _symlink(docs_dir / "alias.md", docs_dir / "garden.md")

    path = tmp_path / "index.json"
    assert main(["index", str(docs_dir), "--index", str(path)]) == 3
    err = capsys.readouterr().err
    assert "warning: skipped leak.md: it resolves to a file outside the document folder" in err
    index = DocIndex.load(path)
    assert set(index.files) == {"alias.md", "garden.md", "kitchen/bread.txt"}
    assert "tomato-pie" not in path.read_text(encoding="utf-8")
    assert "treasure" not in path.read_text(encoding="utf-8")

    assert main(["status", str(docs_dir), "--index", str(path)]) == 0
    assert "skipped leak.md" in capsys.readouterr().err


@pytest.fixture
def junction() -> Iterator[Callable[[Path, Path], None]]:
    """Make Windows junctions, which need no special right, unlike symbolic links."""
    made: list[Path] = []

    def make(link: Path, target: Path) -> None:
        if os.name != "nt":
            pytest.skip("only Windows has junctions")
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
        made.append(link)

    yield make
    for link in made:  # pytest cannot clear a folder with junctions in it
        os.rmdir(link)


def _index_and_status(
    docs_dir: Path, path: Path, capsys: pytest.CaptureFixture[str]
) -> tuple[int, set[str], str]:
    """Index the folder; returns the exit code, the indexed files and the warnings."""
    capsys.readouterr()
    code = main(["index", str(docs_dir), "--index", str(path)])
    err = capsys.readouterr().err
    assert main(["status", str(docs_dir), "--index", str(path)]) == 0
    capsys.readouterr()
    return code, set(DocIndex.load(path).files), err


PLAIN = {"garden.md", "kitchen/bread.txt"}


@pytest.mark.parametrize("link", ["again", "kitchen/up"])
def test_a_junction_to_a_folder_above_it_is_not_a_loop(
    docs_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str],
    junction: Callable[[Path, Path], None], link: str,
):
    """Every file was indexed again on each round, up to the longest path Windows allows."""
    junction(docs_dir / link, docs_dir)
    assert _index_and_status(docs_dir, tmp_path / "i.json", capsys) == (0, PLAIN, "")


def test_a_folder_that_a_junction_makes_reachable_twice_is_indexed_once(
    docs_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str],
    junction: Callable[[Path, Path], None],
):
    junction(docs_dir / "a-link", docs_dir / "kitchen")  # sorts before the folder itself
    junction(docs_dir / "z-link", docs_dir / "kitchen")
    assert _index_and_status(docs_dir, tmp_path / "i.json", capsys) == (0, PLAIN, "")


def test_a_folder_that_only_junctions_lead_to_is_kept(
    docs_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str],
    junction: Callable[[Path, Path], None],
):
    """The target is inside the document folder, but hidden."""
    store = docs_dir / ".store"
    (store / "deep").mkdir(parents=True)
    (store / "one.md").write_text("Basil likes warm soil.\n", encoding="utf-8")
    (store / "deep" / "two.md").write_text("Chives like cool soil.\n", encoding="utf-8")
    junction(docs_dir / "notes", store)
    junction(docs_dir / "other", store)
    expected = PLAIN | {"notes/one.md", "notes/deep/two.md"}
    assert _index_and_status(docs_dir, tmp_path / "i.json", capsys) == (0, expected, "")


def test_a_junction_out_of_the_document_folder_gives_one_warning_and_is_not_listed(
    docs_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str],
    junction: Callable[[Path, Path], None], monkeypatch: pytest.MonkeyPatch,
):
    outside = tmp_path / "private"
    outside.mkdir()
    (outside / "secret.md").write_text("The vault password is tomato-pie.\n", encoding="utf-8")
    (outside / "other.md").write_text("The cellar key is under the mat.\n", encoding="utf-8")
    junction(docs_dir / "linked", outside)
    listed: list[str] = []
    scandir = os.scandir
    monkeypatch.setattr(os, "scandir", lambda path: listed.append(str(path)) or scandir(path))
    code, files, err = _index_and_status(docs_dir, tmp_path / "i.json", capsys)
    assert (code, files) == (3, PLAIN)
    assert err == "warning: skipped linked: it resolves to a folder outside the document folder\n"
    assert listed and not [path for path in listed if "linked" in path or "private" in path]


def test_a_document_folder_reached_through_a_link_is_indexed(
    docs_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str],
    junction: Callable[[Path, Path], None],
):
    link = tmp_path / "link"
    if os.name == "nt":
        junction(link, docs_dir)
    else:
        _symlink(link, docs_dir, directory=True)
    assert _index_and_status(link, tmp_path / "i.json", capsys) == (0, PLAIN, "")


def test_loops_of_symbolic_links_are_not_followed(
    docs_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    _symlink(docs_dir / "kitchen" / "up", docs_dir, directory=True)
    _symlink(docs_dir / "again", docs_dir, directory=True)
    assert _index_and_status(docs_dir, tmp_path / "i.json", capsys) == (0, PLAIN, "")


# --- control characters ---------------------------------------------------------

ESCAPES = "\x1b]0;owned\x07\x1b[2J\x1b[31mred\x9b0m \u202egnp.exe\r\x00\x7f"


def test_escape_control_makes_control_characters_visible():
    assert escape_control("a\x1b[31mb\tc\nd") == "a\\x1b[31mb\tc\nd"
    assert escape_control("a\nb\u2028c", single_line=True) == "a\\x0ab\\u2028c"
    escaped = escape_control(ESCAPES)
    assert escaped.isprintable()
    assert "\\x1b]0;owned\\x07" in escaped and "\\u202e" in escaped and "\\x9b" in escaped
    assert escape_control("Caf\u00e9 \u2714 \u0939\u093f") == "Caf\u00e9 \u2714 \u0939\u093f"


def test_text_output_escapes_control_characters_and_json_does_not(
    docs_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    text = f"# Pager{ESCAPES} duty\n\nThe pager {ESCAPES} rotation changes every Monday morning.\n"
    (docs_dir / "pager.md").write_bytes(text.encode("utf-8"))
    path = tmp_path / "index.json"
    assert main(["index", str(docs_dir), "--index", str(path)]) == 0
    capsys.readouterr()

    for command in ("search", "ask"):
        assert main([command, "pager\x1b[1m rotation", "--index", str(path)]) == 0
        captured = capsys.readouterr()
        assert captured.out.replace("\n", "").isprintable()
        assert "\\x1b[2J" in captured.out
        assert "\x1b" not in captured.out and "\u202e" not in captured.out

        assert main([command, "pager rotation", "--index", str(path), "--json"]) == 0
        payload = json.loads(capsys.readouterr().out)
        hit = (payload.get("results") or payload.get("sources"))[0]
        assert ESCAPES.replace("\r", "\n") in hit["text"]


def test_error_messages_escape_control_characters(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    assert main(["search", "x", "--index", str(tmp_path / "missing\x1b[2J.json")]) == 2
    err = capsys.readouterr().err
    assert "\x1b" not in err and "\\x1b[2J" in err


def test_formatters_escape_every_field():
    from docuquery.chunking import Chunk
    from docuquery.index import RetrievedChunk
    from docuquery.qa import Answer

    chunk = Chunk("a\x1b.md#0", "a\x1b.md", 0, "body\x1b text", 1, 1, heading="H\x1b\nfake")
    hit = RetrievedChunk(chunk=chunk, score=1.0, rank=1)
    answer = Answer(question="q\x1b", text="line\x1b one\nline two", sources=[hit], client="x")
    for rendered in (format_answer(answer), format_hits("q\x1b", [hit])):
        assert "\x1b" not in rendered
        assert rendered.count("\\x1b") >= 3
    assert "H\\x1b\\x0afake" in format_hits("q", [hit])


# --- --source and --min-score -----------------------------------------------------


def test_source_option_limits_results_to_matching_files(
    index_path: Path, capsys: pytest.CaptureFixture[str]
):
    def sources(*extra: str) -> list[str]:
        assert main(["search", "bread garden water", "--index", str(index_path), "--json",
                     "--top-k", "10", *extra]) == 0
        results = json.loads(capsys.readouterr().out)["results"]
        assert [result["rank"] for result in results] == list(range(1, len(results) + 1))
        return sorted({result["source"] for result in results})

    assert sources() == ["garden.md", "kitchen/bread.txt"]
    assert sources("--source", "kitchen/*") == ["kitchen/bread.txt"]
    assert sources("--source", "*.md") == ["garden.md"]
    assert sources("--source", "*.md", "--source", "*.txt") == ["garden.md", "kitchen/bread.txt"]
    assert sources("--source", "nothing/*") == []


def test_source_option_applies_before_top_k(index_path: Path, capsys: pytest.CaptureFixture[str]):
    arguments = ["search", "bread garden water", "--index", str(index_path), "--json", "--top-k", "1"]
    assert main(arguments) == 0
    best = json.loads(capsys.readouterr().out)["results"][0]["source"]
    other = "garden.md" if best != "garden.md" else "kitchen/bread.txt"
    assert main([*arguments, "--source", other]) == 0
    results = json.loads(capsys.readouterr().out)["results"]
    assert [result["source"] for result in results] == [other]
    assert results[0]["rank"] == 1


def test_min_score_option_drops_weak_results(index_path: Path, capsys: pytest.CaptureFixture[str]):
    arguments = ["search", "bread garden water", "--index", str(index_path), "--json", "--top-k", "10"]
    assert main(arguments) == 0
    scores = [result["score"] for result in json.loads(capsys.readouterr().out)["results"]]
    assert len(scores) >= 2 and scores[0] > scores[-1]
    threshold = (scores[0] + scores[1]) / 2 if scores[0] > scores[1] else scores[0]
    assert main([*arguments, "--min-score", str(threshold)]) == 0
    kept = [result["score"] for result in json.loads(capsys.readouterr().out)["results"]]
    assert kept and all(score >= threshold for score in kept) and len(kept) < len(scores)
    assert main([*arguments, "--min-score", "1000"]) == 0
    assert json.loads(capsys.readouterr().out)["results"] == []
    assert main([*arguments, "--min-score", "nan"]) == 2
    assert "--min-score" in capsys.readouterr().err


def test_ask_command_honours_source_and_min_score(
    index_path: Path, capsys: pytest.CaptureFixture[str]
):
    arguments = ["ask", "How long do I bake the loaf?", "--index", str(index_path)]
    assert main([*arguments, "--source", "*.md"]) == 0
    assert "kitchen/bread.txt" not in capsys.readouterr().out
    assert main([*arguments, "--min-score", "1000"]) == 0
    assert "No indexed passage matches the question." in capsys.readouterr().out


# --- status -----------------------------------------------------------------------


def test_status_reports_an_up_to_date_index(
    index_path: Path, docs_dir: Path, capsys: pytest.CaptureFixture[str]
):
    assert main(["status", "--index", str(index_path)]) == 0
    assert "The index is up to date (2 files)." in capsys.readouterr().out
    assert main(["status", str(docs_dir), "--index", str(index_path), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["stale"] is False
    assert payload["changed"] == payload["added"] == payload["removed"] == []
    assert payload["unchanged"] == 2


def test_status_lists_changed_added_and_removed_files(
    index_path: Path, docs_dir: Path, capsys: pytest.CaptureFixture[str]
):
    before = index_path.read_bytes()
    (docs_dir / "garden.md").write_text("# Garden\n\nAll new text here.\n", encoding="utf-8")
    (docs_dir / "new.txt").write_text("A brand new file.\n", encoding="utf-8")
    (docs_dir / "kitchen" / "bread.txt").unlink()

    assert main(["status", "--index", str(index_path)]) == 1
    out = capsys.readouterr().out
    assert "Changed (1):\n  garden.md" in out
    assert "Added (1):\n  new.txt" in out
    assert "Removed (1):\n  kitchen/bread.txt" in out
    assert "The index is out of date." in out

    assert main(["status", "--index", str(index_path), "--json"]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["stale"] is True
    assert payload["changed"] == ["garden.md"]
    assert payload["added"] == ["new.txt"]
    assert payload["removed"] == ["kitchen/bread.txt"]
    assert index_path.read_bytes() == before

    assert main(["index", str(docs_dir), "--index", str(index_path)]) == 0
    capsys.readouterr()
    assert main(["status", "--index", str(index_path)]) == 0


def test_status_reports_bad_input(
    index_path: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    assert main(["status", "--index", str(tmp_path / "missing.json")]) == 2
    assert "run 'docuquery index <dir>' first" in capsys.readouterr().err
    assert main(["status", str(tmp_path / "nowhere"), "--index", str(index_path)]) == 2
    assert "not a directory" in capsys.readouterr().err


# --- eval -------------------------------------------------------------------------

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"


def test_eval_runs_on_the_bundled_example(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    path = tmp_path / "index.json"
    assert main(["index", str(EXAMPLES / "docs"), "--index", str(path)]) == 0
    capsys.readouterr()
    questions = EXAMPLES / "eval" / "qa.jsonl"

    assert main(["eval", str(questions), "--index", str(path)]) == 0
    out = capsys.readouterr().out
    assert "8 questions, top 4 chunks each" in out
    assert "recall@4: " in out and "MRR: " in out

    assert main(["eval", str(questions), "--index", str(path), "--json", "--top-k", "2"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["top_k"] == 2 and payload["questions"] == 8
    assert 0.8 <= payload["recall_at_k"] <= 1.0
    assert 0.8 <= payload["mrr"] <= 1.0
    assert all(len(result["retrieved"]) <= 2 for result in payload["results"])


def test_eval_reports_bad_question_files(
    index_path: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    questions = tmp_path / "qa.jsonl"
    cases = {
        '{"question": "ok", "sources": ["a.md"]}\n\nnot json\n': "qa.jsonl:3: not valid JSON",
        '["a"]\n': "qa.jsonl:1: expected an object",
        '{"question": " ", "sources": ["a.md"]}\n': "qa.jsonl:1: 'question'",
        '{"question": "q", "sources": [""]}\n': "qa.jsonl:1: 'sources'",
        '{"question": "q", "sources": [1]}\n': "qa.jsonl:1: 'sources'",
        '{"question": "q"}\n': "qa.jsonl:1: 'sources'",
        '{"question": "q", "sources": "a.md"}\n': "qa.jsonl:1: 'sources'",
        "\n\n": "no questions found",
    }
    for content, message in cases.items():
        questions.write_text(content, encoding="utf-8")
        assert main(["eval", str(questions), "--index", str(index_path)]) == 2
        assert message in capsys.readouterr().err
    assert main(["eval", str(tmp_path / "none.jsonl"), "--index", str(index_path)]) == 2
    assert "error: " in capsys.readouterr().err
    questions.write_text('{"question": "q", "sources": ["a.md"]}\n', encoding="utf-8")
    assert main(["eval", str(questions), "--index", str(index_path), "--top-k", "0"]) == 2


# --- running as a module ----------------------------------------------------------


def test_python_dash_m_prints_the_version():
    import subprocess

    from docuquery import __version__

    result = subprocess.run(
        [sys.executable, "-m", "docuquery", "--version"],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0
    assert result.stdout.strip() == f"docuquery {__version__}"
