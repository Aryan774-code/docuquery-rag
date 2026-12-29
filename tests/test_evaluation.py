"""Scores of the bundled question set (examples/handbook, examples/eval/handbook.jsonl).

The numbers are pinned on purpose. A change to the chunker, the tokenizer or
the scoring that moves them, up or down, has to update this file, the README
and docs/evaluation.md together.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import pytest

from docuquery.evaluate import EvalReport, evaluate, load_cases
from docuquery.index import build_index

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"

# kind: (questions, recall@1, recall@3, recall@4, MRR)
EXPECTED = {
    "direct": (20, 1.000, 1.000, 1.000, 1.000),
    "paraphrase": (20, 0.600, 0.750, 0.800, 0.688),
    "shared": (16, 0.875, 1.000, 1.000, 0.938),
    "multi": (6, 0.306, 0.694, 0.833, 0.833),
}


@pytest.fixture(scope="module")
def report() -> EvalReport:
    index = build_index(EXAMPLES / "handbook")
    return evaluate(index, load_cases(EXAMPLES / "eval" / "handbook.jsonl"), top_k=4)


def test_the_set_is_as_large_and_as_varied_as_the_documentation_says():
    cases = load_cases(EXAMPLES / "eval" / "handbook.jsonl")
    index = build_index(EXAMPLES / "handbook")
    assert len(index.files) == 20 and len(index.sources) == 20
    assert len(cases) == 73
    kinds = Counter(case.kind for case in cases)
    assert kinds == {"direct": 20, "paraphrase": 20, "shared": 16, "multi": 6, "none": 11}
    assert len({case.question for case in cases}) == len(cases)
    for case in cases:
        assert set(case.expected) <= set(index.files), case.question
        assert bool(case.expected) == (case.kind != "none")
        assert (len(case.expected) > 1) == (case.kind == "multi")
    # Every document is the answer to at least two questions.
    answered = Counter(source for case in cases for source in case.expected)
    assert set(answered) == set(index.files) and min(answered.values()) >= 2


def test_overall_scores(report: EvalReport):
    assert len(report.answerable) == 62
    assert round(report.recall_at(1), 3) == 0.772
    assert round(report.recall_at(3), 3) == 0.890
    assert round(report.recall_at(4), 3) == 0.919
    assert round(report.mrr, 3) == 0.867
    assert (report.no_answer_correct, report.no_answer) == (3, 11)


@pytest.mark.parametrize("kind", EXPECTED)
def test_scores_by_kind(report: EvalReport, kind: str):
    part = report.by_kind()[kind]
    scores = (part.recall_at(1), part.recall_at(3), part.recall_at(4), part.mrr)
    assert (len(part.results), *(round(score, 3) for score in scores)) == EXPECTED[kind]


@pytest.mark.parametrize(
    ("min_score", "recall_1", "recall_3", "mrr", "empty"),
    [(3, 0.750, 0.847, 0.823, 3), (4, 0.694, 0.750, 0.734, 5), (5, 0.565, 0.589, 0.589, 6),
     (6, 0.532, 0.540, 0.548, 11)],
)
def test_a_score_threshold_trades_recall_for_empty_results(
    min_score: float, recall_1: float, recall_3: float, mrr: float, empty: int
):
    index = build_index(EXAMPLES / "handbook")
    cases = load_cases(EXAMPLES / "eval" / "handbook.jsonl")
    report = evaluate(index, cases, top_k=4, min_score=min_score)
    assert round(report.recall_at(1), 3) == recall_1
    assert round(report.recall_at(3), 3) == recall_3
    assert round(report.mrr, 3) == mrr
    assert report.no_answer_correct == empty


def test_line_endings_do_not_change_the_scores(tmp_path: Path, report: EvalReport):
    for path in (EXAMPLES / "handbook").rglob("*.*"):
        target = tmp_path / path.relative_to(EXAMPLES / "handbook")
        target.parent.mkdir(parents=True, exist_ok=True)
        text = path.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        target.write_bytes(text)
    windows = evaluate(build_index(tmp_path), load_cases(EXAMPLES / "eval" / "handbook.jsonl"))
    assert [result.retrieved for result in windows.results] == [
        result.retrieved for result in report.results
    ]
