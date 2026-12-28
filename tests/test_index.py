import json
import os
from pathlib import Path

import pytest

from docuquery.chunking import Chunk, iter_documents
from docuquery.index import FORMAT_VERSION, DocIndex, IndexFormatError, build_index, chunk_terms


def test_build_index_covers_only_supported_files(index: DocIndex):
    assert index.sources == ["garden.md", "kitchen/bread.txt"]
    assert {chunk.source for chunk in index.chunks} == set(index.sources)
    assert len(index.bm25) == len(index.chunks)


def test_search_finds_the_right_document(index: DocIndex):
    hits = index.search("How long should I bake the loaf?")
    assert hits
    assert hits[0].chunk.source == "kitchen/bread.txt"
    assert hits[0].rank == 1
    assert [hit.rank for hit in hits] == list(range(1, len(hits) + 1))
    assert all(earlier.score >= later.score for earlier, later in zip(hits, hits[1:]))


def test_search_matches_plural_and_singular_forms(index: DocIndex):
    hits = index.search("tomato sunlight")
    assert hits[0].chunk.source == "garden.md"


def test_search_with_no_matching_terms_returns_nothing(index: DocIndex):
    assert index.search("quantum chromodynamics") == []


def test_save_and_load_round_trip(index: DocIndex, tmp_path: Path):
    path = tmp_path / "nested" / "index.json"
    index.save(path)
    loaded = DocIndex.load(path)

    assert loaded.chunks == index.chunks
    assert loaded.sources == index.sources
    assert (loaded.chunk_size, loaded.overlap) == (20, 5)
    query = "compost aerated"
    assert [(hit.chunk.id, hit.score) for hit in loaded.search(query)] == [
        (hit.chunk.id, hit.score) for hit in index.search(query)
    ]


def test_saved_index_is_plain_json(index: DocIndex, tmp_path: Path):
    path = tmp_path / "index.json"
    index.save(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["format_version"] == FORMAT_VERSION
    assert set(data) >= {"chunks", "bm25", "sources", "chunk_size", "overlap"}


def test_load_rejects_wrong_version(tmp_path: Path):
    path = tmp_path / "index.json"
    path.write_text(json.dumps({"format_version": 999}), encoding="utf-8")
    with pytest.raises(IndexFormatError):
        DocIndex.load(path)


def test_load_rejects_invalid_json(tmp_path: Path):
    path = tmp_path / "index.json"
    path.write_text("not json", encoding="utf-8")
    with pytest.raises(IndexFormatError):
        DocIndex.load(path)


def test_load_rejects_missing_fields(tmp_path: Path):
    path = tmp_path / "index.json"
    path.write_text(json.dumps({"format_version": FORMAT_VERSION}), encoding="utf-8")
    with pytest.raises(IndexFormatError):
        DocIndex.load(path)


def test_load_missing_file_raises_file_not_found(tmp_path: Path):
    with pytest.raises(FileNotFoundError):
        DocIndex.load(tmp_path / "missing.json")


def test_build_index_on_empty_folder_has_no_chunks(tmp_path: Path):
    empty = tmp_path / "empty"
    empty.mkdir()
    assert build_index(empty).chunks == []


def damaged(index: DocIndex, **changes: object) -> dict[str, object]:
    return {**index.to_dict(), **changes}


@pytest.mark.parametrize(
    "changes",
    [
        {"chunk_size": None},
        {"sources": None},
        {"files": []},
        {"chunks": {}},
        {"bm25": {"k1": 1.5, "b": 0.75, "doc_lengths": [], "postings": []}},
    ],
)
def test_load_rejects_fields_of_the_wrong_type(
    index: DocIndex, tmp_path: Path, changes: dict[str, object]
):
    path = tmp_path / "index.json"
    path.write_text(json.dumps(damaged(index, **changes)), encoding="utf-8")
    with pytest.raises(IndexFormatError):
        DocIndex.load(path)


def test_load_rejects_postings_that_point_past_the_chunks(index: DocIndex, tmp_path: Path):
    data = index.to_dict()
    data["bm25"]["postings"]["compost"] = [[999, 1]]
    path = tmp_path / "index.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(IndexFormatError):
        DocIndex.load(path)


def test_load_rejects_bytes_that_are_not_utf8(tmp_path: Path):
    path = tmp_path / "index.json"
    path.write_bytes(b"\xff\xfe\x00")
    with pytest.raises(IndexFormatError):
        DocIndex.load(path)


def test_save_handles_file_names_that_are_not_valid_unicode(tmp_path: Path):
    index = build_index_of(tmp_path / "docs", {"a.txt": b"hello world"})
    index.files["caf\udce9.txt"] = "0"
    path = tmp_path / "index.json"
    index.save(path)
    assert DocIndex.load(path).files == index.files


def test_failed_save_keeps_the_old_index(
    index: DocIndex, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    path = tmp_path / "out" / "index.json"
    index.save(path)
    before = path.read_bytes()

    def fail(source: object, target: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(OSError, match="disk full"):
        index.save(path)
    assert path.read_bytes() == before
    assert list(path.parent.iterdir()) == [path]


def build_index_of(root: Path, files: dict[str, bytes]) -> DocIndex:
    root.mkdir()
    for name, content in files.items():
        (root / name).write_bytes(content)
    return build_index(root)


def test_byte_order_mark_is_not_part_of_the_text(tmp_path: Path):
    bom = b"\xef\xbb\xbf"
    index = build_index_of(
        tmp_path / "docs", {"empty.txt": bom, "guide.md": bom + b"# Guide\r\n\r\nBody text.\r\n"}
    )
    assert index.sources == ["guide.md"]
    assert index.chunks[0].text == "# Guide\n\nBody text."
    assert (index.chunks[0].citation, index.chunks[0].heading) == ("guide.md:1-3", "Guide")
    assert dict(iter_documents(tmp_path / "docs"))["empty.txt"] == ""


def test_heading_terms_are_added_only_when_the_text_lacks_them():
    shared = {"source": "a.md", "start_line": 1, "end_line": 1, "heading": "Guide > Rollback"}
    first = Chunk(id="a.md#0", index=0, text="## Rollback\n\nRestore builds.", **shared)
    second = Chunk(id="a.md#1", index=1, text="It takes minutes.", **shared)
    assert chunk_terms(first) == ["rollback", "restore", "build", "guide"]
    assert chunk_terms(second) == ["take", "minute", "guide", "rollback"]


def test_later_chunks_of_a_section_are_found_by_its_heading(tmp_path: Path):
    body = " ".join(f"Step {number} is described here." for number in range(20))
    index = build_index_of(tmp_path / "docs", {"a.md": f"# Rollback\n\n{body}".encode()})
    assert len(index.search("rollback", top_k=10)) == len(index.chunks) == 1
    index = build_index(tmp_path / "docs", chunk_size=30, overlap=0)
    assert len(index.chunks) > 2
    assert len(index.search("rollback", top_k=10)) == len(index.chunks)


# --- values in a loaded index are checked -----------------------------------------


def _edited(index: DocIndex, edit) -> dict:
    data = json.loads(json.dumps(index.to_dict()))
    edit(data)
    return data


def _set(path: list, value):
    def edit(data: dict) -> None:
        target = data
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = value

    return edit


def _rename_source(name: str):
    def edit(data: dict) -> None:
        old = data["chunks"][0]["source"]
        for chunk in data["chunks"]:
            if chunk["source"] == old:
                chunk["source"] = name
        data["sources"] = [name if source == old else source for source in data["sources"]]
        data["files"][name] = data["files"].pop(old)

    return edit


@pytest.mark.parametrize(
    "edit",
    [
        _set(["bm25", "k1"], float("nan")),
        _set(["bm25", "k1"], float("inf")),
        _set(["bm25", "k1"], -1),
        _set(["bm25", "b"], float("nan")),
        _set(["bm25", "b"], 2),
        _set(["chunks", 0, "source"], "../../etc/passwd"),
        _rename_source("../../etc/passwd"),
        _rename_source("/etc/passwd"),
        _rename_source("docs\\..\\..\\secret.md"),
        _rename_source(""),
        _set(["chunks", 0, "source"], "unknown.md"),
        _set(["chunks", 0, "start_line"], -5),
        _set(["chunks", 0, "start_line"], 0),
        _set(["chunks", 0, "end_line"], 0),
        _set(["chunks", 0, "index"], -1),
        _set(["chunk_size"], 0),
        _set(["overlap"], 10**6),
        _set(["sources"], ["missing.md"]),
        _set(["bm25", "doc_lengths", 0], -3),
    ],
)
def test_bad_values_in_an_index_file_are_rejected(index: DocIndex, tmp_path: Path, edit):
    data = _edited(index, edit)
    with pytest.raises(IndexFormatError):
        DocIndex.from_dict(data)
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(data), encoding="utf-8")  # NaN and Infinity as Python writes them
    with pytest.raises(IndexFormatError):
        DocIndex.load(path)


def test_an_unedited_index_still_loads(index: DocIndex):
    assert DocIndex.from_dict(_edited(index, lambda data: None)).to_dict() == index.to_dict()


def test_bm25_rejects_non_finite_parameters():
    from docuquery.bm25 import BM25Index

    for k1 in (float("nan"), float("inf")):
        with pytest.raises(ValueError):
            BM25Index(k1=k1)
    with pytest.raises(ValueError):
        BM25Index(b=float("nan"))
