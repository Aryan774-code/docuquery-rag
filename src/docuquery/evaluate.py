"""Measure retrieval quality against a file of questions with known sources.

The file is JSON Lines: one object per line with a ``question`` and the list of
``sources`` (file paths as they appear in citations) that answer it::

    {"question": "How long does a rollback take?", "sources": ["deployment.md"]}

Only retrieval is measured. No answer is generated and no model is called.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from docuquery.index import DocIndex


class EvalFormatError(ValueError):
    """Raised when a question file cannot be used. The message names file and line."""


@dataclass(frozen=True, slots=True)
class EvalCase:
    """One question and the source files expected among its results."""

    question: str
    expected: tuple[str, ...]
    line: int


@dataclass(frozen=True, slots=True)
class EvalResult:
    """The outcome for one question.

    ``first_rank`` is the 1-based rank of the best chunk from an expected
    source, or ``None`` if none was retrieved. ``recall`` is the fraction of
    the expected sources that were retrieved.
    """

    case: EvalCase
    retrieved: tuple[str, ...]
    first_rank: int | None
    recall: float

    @property
    def reciprocal_rank(self) -> float:
        """``1 / first_rank``, or 0.0 when no expected source was retrieved."""
        return 1.0 / self.first_rank if self.first_rank else 0.0

    def to_dict(self) -> dict[str, Any]:
        """Serialise the result to a JSON-compatible dict."""
        return {
            "question": self.case.question,
            "expected": list(self.case.expected),
            "retrieved": list(self.retrieved),
            "first_rank": self.first_rank,
            "recall": round(self.recall, 4),
            "reciprocal_rank": round(self.reciprocal_rank, 4),
        }


@dataclass(frozen=True, slots=True)
class EvalReport:
    """Per-question results and their means over all questions."""

    top_k: int
    results: tuple[EvalResult, ...]

    @property
    def recall(self) -> float:
        """Mean recall over all questions (recall@k)."""
        return sum(result.recall for result in self.results) / len(self.results)

    @property
    def mrr(self) -> float:
        """Mean reciprocal rank over all questions."""
        return sum(result.reciprocal_rank for result in self.results) / len(self.results)

    def to_dict(self) -> dict[str, Any]:
        """Serialise the report to a JSON-compatible dict."""
        return {
            "top_k": self.top_k,
            "questions": len(self.results),
            "recall_at_k": round(self.recall, 4),
            "mrr": round(self.mrr, 4),
            "results": [result.to_dict() for result in self.results],
        }


def load_cases(path: Path) -> list[EvalCase]:
    """Read the questions in the JSON Lines file ``path``. Blank lines are ignored.

    Raises:
        OSError: if the file cannot be read.
        EvalFormatError: if a line is not a valid question, or there are none.
    """

    def fail(number: int, message: str) -> EvalFormatError:
        return EvalFormatError(f"{path.as_posix()}:{number}: {message}")

    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except UnicodeDecodeError as exc:
        raise EvalFormatError(f"{path.as_posix()}: not valid UTF-8 ({exc.reason})") from exc
    cases: list[EvalCase] = []
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except (json.JSONDecodeError, RecursionError) as exc:
            raise fail(number, f"not valid JSON ({exc})") from exc
        if not isinstance(item, dict):
            raise fail(number, "expected an object with 'question' and 'sources'")
        question, sources = item.get("question"), item.get("sources")
        if not isinstance(question, str) or not question.strip():
            raise fail(number, "'question' must be a non-empty string")
        if (
            not isinstance(sources, list)
            or not sources
            or not all(isinstance(source, str) and source for source in sources)
        ):
            raise fail(number, "'sources' must be a non-empty list of file paths")
        cases.append(EvalCase(question, tuple(dict.fromkeys(sources)), number))
    if not cases:
        raise EvalFormatError(f"{path.as_posix()}: no questions found")
    return cases


def evaluate(index: DocIndex, cases: list[EvalCase], top_k: int = 4) -> EvalReport:
    """Search ``index`` for every question and score the results.

    Raises:
        ValueError: if ``cases`` is empty or ``top_k`` is not positive.
    """
    if not cases:
        raise ValueError("there are no questions to evaluate")
    if top_k <= 0:
        raise ValueError("top_k must be a positive integer")
    results = []
    for case in cases:
        retrieved = tuple(hit.chunk.source for hit in index.search(case.question, top_k=top_k))
        expected = set(case.expected)
        first_rank = next(
            (rank for rank, source in enumerate(retrieved, start=1) if source in expected), None
        )
        recall = len(expected.intersection(retrieved)) / len(expected)
        results.append(EvalResult(case, retrieved, first_rank, recall))
    return EvalReport(top_k=top_k, results=tuple(results))
