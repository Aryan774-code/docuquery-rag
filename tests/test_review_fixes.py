"""Regression tests for problems found when the 0.2.0 changes were reviewed."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from docuquery.chunking import Chunk, chunk_text
from docuquery.cli import main
from docuquery.evaluate import EvalCase, evaluate, load_cases
from docuquery.index import DocIndex, RetrievedChunk, build_index
from docuquery.llm import ExtractiveClient
from docuquery.text import split_sentences, stem, tokenize

# --- plurals ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("plural", "singular"),
    [
        ("statuses", "status"),
        ("viruses", "virus"),
        ("bonuses", "bonus"),
        ("buses", "bus"),
        ("houses", "house"),
        ("causes", "cause"),
        ("clauses", "clause"),
        ("indices", "index"),
        ("matrices", "matrix"),
        ("vertices", "vertex"),
        ("appendices", "appendix"),
        ("analyses", "analysis"),
        ("criteria", "criterion"),
        ("children", "child"),
    ],
)
def test_more_plurals_meet_their_singular(plural: str, singular: str):
    assert stem(plural) == stem(singular)
    assert tokenize(plural.upper()) == tokenize(singular)


def test_the_new_plural_rules_leave_short_words_alone():
    assert stem("use") == "use"
    assert stem("uses") == "use"
    assert stem("status") == "status"
    assert stem("indexes") == stem("index") == "index"


# --- code fences ------------------------------------------------------------------

CODE_DOCUMENT = (
    "# Tool\n\n"
    "```\n"
    + "\n".join(f"line{number} = value number {number} here" for number in range(40))
    + "\n```\n\n"
    "Prose after the code block is quoted.\n"
)


def test_chunks_record_the_fence_that_is_open_where_they_start():
    chunks = chunk_text(CODE_DOCUMENT, "tool.md", chunk_size=30, overlap=5)
    assert len(chunks) > 3
    assert chunks[0].open_fence == ""
    assert all(chunk.open_fence == "```" for chunk in chunks[1:])
    assert all(chunk.open_fence == "" for chunk in chunk_text(CODE_DOCUMENT, "tool.txt", 30, 5))


def test_a_chunk_from_the_middle_of_a_code_block_has_no_sentences():
    chunks = chunk_text(CODE_DOCUMENT, "tool.md", chunk_size=30, overlap=5)
    middle = chunks[2]
    assert "```" not in middle.text
    assert split_sentences(middle.text, open_fence=middle.open_fence) == []
    last = chunks[-1]
    assert split_sentences(last.text, open_fence=last.open_fence) == [
        "Prose after the code block is quoted."
    ]


def test_split_sentences_does_not_guess_where_a_fence_started():
    # Without open_fence the text is read as a whole document: the first fence opens a block.
    text = "x = compute the value now\n```\nAfter the block comes a sentence.\n"
    assert split_sentences(text) == ["x = compute the value now"]
    assert split_sentences(text, open_fence="```") == ["After the block comes a sentence."]
    # A longer fence is only closed by a fence that is at least as long.
    text = "code\n```\nstill code here\n~~~~\nProse at last.\n"
    assert split_sentences(text, open_fence="~~~~") == ["Prose at last."]


def test_a_chunk_that_starts_after_the_info_string_of_a_fence_is_code():
    document = "```python " + " ".join(f"word{number}" for number in range(12)) + "\ncode = 1\n```\n"
    chunks = chunk_text(document, "a.md", chunk_size=5, overlap=0)
    assert [chunk.open_fence for chunk in chunks] == ["", "```", "```", "```"]
    assert all(
        split_sentences(chunk.text, open_fence=chunk.open_fence) == [] for chunk in chunks
    )


def test_the_extractive_client_never_quotes_the_middle_of_a_code_block():
    chunks = chunk_text(CODE_DOCUMENT, "tool.md", chunk_size=30, overlap=5)
    hits = [RetrievedChunk(chunk=chunk, score=1.0, rank=rank) for rank, chunk in enumerate(chunks, 1)]
    answer = ExtractiveClient(max_sentences=50).answer("value number here quoted block", hits)
    assert answer == f"Prose after the code block is quoted. [{len(chunks)}]"


def test_open_fence_survives_the_index_file_and_bad_values_are_rejected(tmp_path: Path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "tool.md").write_text(CODE_DOCUMENT, encoding="utf-8")
    index = build_index(tmp_path / "docs", chunk_size=30, overlap=5)
    index.save(tmp_path / "index.json")
    loaded = DocIndex.load(tmp_path / "index.json")
    assert [chunk.open_fence for chunk in loaded.chunks] == [c.open_fence for c in index.chunks]
    assert loaded.chunks[1].open_fence == "```"

    data = index.chunks[1].to_dict()
    with pytest.raises(ValueError, match="open_fence"):
        Chunk.from_dict({**data, "open_fence": "<script>"})


# --- eval -------------------------------------------------------------------------


@pytest.fixture
def index_path(docs_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Path:
    path = tmp_path / "out" / "index.json"
    assert main(["index", str(docs_dir), "--index", str(path)]) == 0
    capsys.readouterr()
    return path


def test_eval_warns_about_an_expected_source_that_is_not_indexed(
    index_path: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    questions = tmp_path / "qa.jsonl"
    questions.write_text(
        '{"question": "tomato sunlight", "sources": ["gardn.md"]}\n', encoding="utf-8"
    )
    assert main(["eval", str(questions), "--index", str(index_path)]) == 0
    captured = capsys.readouterr()
    assert "warning: " in captured.err
    assert "qa.jsonl:1" in captured.err and "gardn.md" in captured.err
    assert "recall@4: 0.000" in captured.out


def test_eval_reports_recall_at_one_and_three(index: DocIndex):
    cases = [
        EvalCase("sourdough starter flour", ("kitchen/bread.txt",), 1),
        EvalCase("compost tomatoes bread", ("garden.md", "kitchen/bread.txt"), 2),
    ]
    report = evaluate(index, cases, top_k=4)
    assert report.cutoffs == (1, 3, 4)
    assert report.recall_at(1) == pytest.approx(0.75)
    assert report.recall_at(4) == report.recall == pytest.approx(1.0)
    assert report.to_dict()["recall_at"] == {"1": 0.75, "3": 1.0, "4": 1.0}
    assert evaluate(index, cases, top_k=2).cutoffs == (1, 2)


def test_eval_counts_questions_without_an_answer_separately(
    index_path: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    questions = tmp_path / "qa.jsonl"
    questions.write_text(
        '{"question": "sourdough starter", "sources": ["kitchen/bread.txt"]}\n'
        '{"question": "Who won the chess tournament?", "sources": []}\n'
        '{"question": "How much water does a cactus need?", "sources": []}\n',
        encoding="utf-8",
    )
    cases = load_cases(questions)
    assert [case.expected for case in cases] == [("kitchen/bread.txt",), (), ()]

    assert main(["eval", str(questions), "--index", str(index_path)]) == 0
    out = capsys.readouterr().out
    assert "recall@1: 1.000" in out and "MRR: 1.000" in out
    assert "no-answer questions with nothing retrieved: 1 of 2" in out

    arguments = ["eval", str(questions), "--index", str(index_path), "--json"]
    assert main([*arguments, "--min-score", "1.5"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["questions"] == 3 and payload["answerable"] == 1
    assert payload["no_answer"] == {"questions": 2, "correct": 2}
    assert payload["recall_at_k"] == 1.0
    assert payload["results"][1]["first_rank"] is None


def test_eval_with_only_no_answer_questions_has_no_recall(
    index_path: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    questions = tmp_path / "qa.jsonl"
    questions.write_text('{"question": "chess tournament", "sources": []}\n', encoding="utf-8")
    assert main(["eval", str(questions), "--index", str(index_path)]) == 0
    out = capsys.readouterr().out
    assert "recall@" not in out and "MRR" not in out
    assert "no-answer questions with nothing retrieved: 1 of 1" in out
    assert main(["eval", str(questions), "--index", str(index_path), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["recall_at_k"] is None and payload["mrr"] is None


# --- ask --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "option", [["--max-tokens", "0"], ["--timeout", "0"], ["--timeout", "nan"], ["--timeout", "-3"]]
)
def test_ask_rejects_bad_option_values_as_a_usage_error(
    index_path: Path, capsys: pytest.CaptureFixture[str], option: list[str]
):
    assert main(["ask", "compost", "--index", str(index_path), *option]) == 2
    assert f"error: {option[0]} must be" in capsys.readouterr().err
