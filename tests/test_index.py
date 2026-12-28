import json
from pathlib import Path

import pytest

from docuquery.index import FORMAT_VERSION, DocIndex, IndexFormatError, build_index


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
