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


def test_chunks_record_which_of_their_lines_are_code():
    chunks = chunk_text(CODE_DOCUMENT, "tool.md", chunk_size=30, overlap=5)
    assert len(chunks) > 3
    assert chunks[0].code_lines == ((2, 6),)
    assert all(chunk.code_lines == ((0, 4),) for chunk in chunks[1:-1])
    assert chunks[-1].code_lines == ((0, 1),)
    assert all(chunk.code_lines == () for chunk in chunk_text(CODE_DOCUMENT, "tool.txt", 30, 5))


def test_a_chunk_from_the_middle_of_a_code_block_has_no_sentences():
    chunks = chunk_text(CODE_DOCUMENT, "tool.md", chunk_size=30, overlap=5)
    middle = chunks[2]
    assert "```" not in middle.text
    assert split_sentences(middle.text, code_lines=middle.code_lines) == []
    last = chunks[-1]
    assert split_sentences(last.text, code_lines=last.code_lines) == [
        "Prose after the code block is quoted."
    ]


def test_split_sentences_does_not_guess_where_a_fence_started():
    # Without code_lines the text is read as a whole document: the first fence opens a block.
    text = "x = compute the value now\n```\nAfter the block comes a sentence.\n"
    assert split_sentences(text) == ["x = compute the value now"]
    assert split_sentences(text, code_lines=[(0, 1)]) == ["After the block comes a sentence."]
    # Ranges that reach past the text are cut to it.
    assert split_sentences("One real sentence here.", code_lines=[(5, 9), (-3, -1)]) == [
        "One real sentence here."
    ]


def test_a_chunk_that_starts_after_the_info_string_of_a_fence_is_code():
    document = "```python " + " ".join(f"word{number}" for number in range(12)) + "\ncode = 1\n```\n"
    chunks = chunk_text(document, "a.md", chunk_size=5, overlap=0)
    assert [chunk.code_lines for chunk in chunks] == [((0, 0),), ((0, 0),), ((0, 0),), ((0, 1),)]
    assert all(
        split_sentences(chunk.text, code_lines=chunk.code_lines) == [] for chunk in chunks
    )


def test_a_prose_line_cut_at_something_that_looks_like_a_fence_stays_prose():
    document = "Start of a long line that mentions ``` in the middle of it and goes on.\n"
    chunks = chunk_text(document, "a.md", chunk_size=7, overlap=0)
    assert chunks[1].text.startswith("```")
    assert chunks[1].code_lines == ()
    assert split_sentences(chunks[1].text, code_lines=chunks[1].code_lines) == [
        "``` in the middle of it and"
    ]


def test_front_matter_is_never_quoted_as_a_sentence():
    document = "---\ntitle: A title of several words\n---\n\nThe body has one sentence.\n"
    (chunk,) = chunk_text(document, "a.md")
    assert chunk.code_lines == ((0, 2),)
    assert split_sentences(chunk.text, code_lines=chunk.code_lines) == ["The body has one sentence."]


def test_the_extractive_client_never_quotes_the_middle_of_a_code_block():
    chunks = chunk_text(CODE_DOCUMENT, "tool.md", chunk_size=30, overlap=5)
    hits = [RetrievedChunk(chunk=chunk, score=1.0, rank=rank) for rank, chunk in enumerate(chunks, 1)]
    answer = ExtractiveClient(max_sentences=50).answer("value number here quoted block", hits)
    assert answer == f"Prose after the code block is quoted. [{len(chunks)}]"


def test_code_lines_survive_the_index_file_and_bad_values_are_rejected(tmp_path: Path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "tool.md").write_text(CODE_DOCUMENT, encoding="utf-8")
    index = build_index(tmp_path / "docs", chunk_size=30, overlap=5)
    index.save(tmp_path / "index.json")
    loaded = DocIndex.load(tmp_path / "index.json")
    assert loaded.chunks == index.chunks
    assert loaded.chunks[1].code_lines == ((0, 4),)

    data = index.chunks[1].to_dict()
    for bad in ("0-4", [[0]], [[0, "4"]], [[True, 1]], [[3, 2]], [[0, 99]], [[2, 3], [1, 4]], [[-1, 0]]):
        with pytest.raises(ValueError, match="code_lines"):
            Chunk.from_dict({**data, "code_lines": bad})
        with pytest.raises(ValueError, match="heading_lines"):
            Chunk.from_dict({**data, "heading_lines": bad})


def test_every_chunk_says_which_of_its_lines_are_headings(tmp_path: Path):
    (tmp_path / "docs").mkdir()
    text = "# One\n\nTwo words\n=========\n\nText here.\n\n```\n# code\n```\n\n## a b c d e f\n\nEnd.\n"
    (tmp_path / "docs" / "a.md").write_text(text, encoding="utf-8")
    index = build_index(tmp_path / "docs", chunk_size=4, overlap=0)
    index.save(tmp_path / "index.json")
    assert DocIndex.load(tmp_path / "index.json").chunks == index.chunks
    found = {
        chunk.start_line + number
        for chunk in index.chunks
        for first, last in chunk.heading_lines or ()
        for number in range(first, last + 1)
    }
    assert found == {1, 3, 4, 12}
    assert all(chunk.heading_lines == () for chunk in chunk_text(text, "a.txt", 4, 0))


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


def test_eval_breaks_the_scores_down_by_kind(
    index_path: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    questions = tmp_path / "qa.jsonl"
    questions.write_text(
        '{"question": "sourdough starter", "sources": ["kitchen/bread.txt"], "kind": "easy"}\n'
        '{"question": "aerated tomatoes", "sources": ["kitchen/bread.txt"], "kind": "hard"}\n'
        '{"question": "compost", "sources": ["garden.md"], "kind": "easy"}\n'
        '{"question": "chess tournament", "sources": [], "kind": "none"}\n',
        encoding="utf-8",
    )
    assert [case.kind for case in load_cases(questions)] == ["easy", "hard", "easy", "none"]
    assert main(["eval", str(questions), "--index", str(index_path), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert list(payload["by_kind"]) == ["easy", "hard", "none"]
    assert payload["by_kind"]["easy"]["questions"] == 2
    assert payload["by_kind"]["easy"]["recall_at"]["1"] == 1.0
    assert payload["by_kind"]["hard"]["mrr"] == 0.0
    assert payload["by_kind"]["none"]["no_answer"] == {"questions": 1, "correct": 1}
    assert payload["results"][1]["kind"] == "hard"

    assert main(["eval", str(questions), "--index", str(index_path)]) == 0
    out = capsys.readouterr().out
    lines = out.splitlines()
    header = next(number for number, line in enumerate(lines) if line.startswith("kind"))
    assert lines[header].split() == ["kind", "questions", "recall@1", "recall@3", "recall@4", "MRR"]
    assert lines[header + 1].split() == ["easy", "2", "1.000", "1.000", "1.000", "1.000"]
    assert lines[header + 2].split() == ["hard", "1", "0.000", "0.000", "0.000", "0.000"]
    assert lines[header + 3].split() == ["none", "1", "-", "-", "-", "-"]

    questions.write_text('{"question": "q", "sources": ["a.md"], "kind": 3}\n', encoding="utf-8")
    assert main(["eval", str(questions), "--index", str(index_path)]) == 2
    assert "qa.jsonl:1: 'kind' must be a string" in capsys.readouterr().err


def test_eval_without_kinds_prints_no_breakdown(
    index_path: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    questions = tmp_path / "qa.jsonl"
    questions.write_text('{"question": "compost", "sources": ["garden.md"]}\n', encoding="utf-8")
    assert main(["eval", str(questions), "--index", str(index_path)]) == 0
    assert "kind" not in capsys.readouterr().out
    assert main(["eval", str(questions), "--index", str(index_path), "--json"]) == 0
    assert "by_kind" not in json.loads(capsys.readouterr().out)


def test_a_question_may_contain_a_unicode_line_separator(tmp_path: Path):
    questions = tmp_path / "qa.jsonl"
    line = json.dumps({"question": "first\u2028second\x85third", "sources": ["a.md"]}, ensure_ascii=False)
    questions.write_bytes(f"{line}\r\n\r\n{line}\n".encode())
    cases = load_cases(questions)
    assert [case.question for case in cases] == ["first\u2028second\x85third"] * 2
    assert [case.line for case in cases] == [1, 3]
