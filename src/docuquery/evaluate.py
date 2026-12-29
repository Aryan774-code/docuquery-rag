"""Measure retrieval quality against a file of questions with known sources.

The file is JSON Lines: one object per line with a ``question`` and the list of
``sources`` (file paths as they appear in citations) that answer it::

    {"question": "How long does a rollback take?", "sources": ["deployment.md"]}

A line may also carry a ``kind``, any label such as ``"paraphrase"``; the
scores are then reported for each kind as well.

An empty list marks a question that the documents do not answer. Such a
question counts as handled correctly when nothing is retrieved for it, and it
is left out of recall and MRR.

Only retrieval is measured. No answer is generated and no model is called.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from docuquery.index import DocIndex, RetrievedChunk


class EvalFormatError(ValueError):
    """Raised when a question file cannot be used. The message names file and line."""


@dataclass(frozen=True, slots=True)
class EvalCase:
    """One question and the source files expected among its results.

    ``expected`` is empty for a question the documents do not answer. ``kind``
    is an optional label that groups questions in the report.
    """

    question: str
    expected: tuple[str, ...]
    line: int
    kind: str = ""


@dataclass(frozen=True, slots=True)
class EvalResult:
    """The outcome for one question.

    ``first_rank`` is the 1-based rank of the best chunk from an expected
    source, or ``None`` if none was retrieved. ``recall`` is the fraction of
    the expected sources that were retrieved; for a question without an answer
    it is 1.0 when nothing was retrieved and 0.0 otherwise.
    """

    case: EvalCase
    retrieved: tuple[str, ...]
    first_rank: int | None
    recall: float

    def recall_at(self, cutoff: int) -> float:
        """The fraction of the expected sources among the first ``cutoff`` chunks."""
        expected = set(self.case.expected)
        if not expected:
            return self.recall
        return len(expected.intersection(self.retrieved[:cutoff])) / len(expected)

    @property
    def reciprocal_rank(self) -> float:
        """``1 / first_rank``, or 0.0 when no expected source was retrieved."""
        return 1.0 / self.first_rank if self.first_rank else 0.0

    def to_dict(self) -> dict[str, Any]:
        """Serialise the result to a JSON-compatible dict."""
        kind = {"kind": self.case.kind} if self.case.kind else {}
        return {
            "question": self.case.question,
            **kind,
            "expected": list(self.case.expected),
            "retrieved": list(self.retrieved),
            "first_rank": self.first_rank,
            "recall": round(self.recall, 4),
            "reciprocal_rank": round(self.reciprocal_rank, 4),
        }


@dataclass(frozen=True, slots=True)
class EvalReport:
    """Per-question results and their means.

    Recall and MRR are means over the questions that have an answer
    (:attr:`answerable`). Questions without one are counted in
    :attr:`no_answer` and :attr:`no_answer_correct`. With no answerable
    question at all, recall and MRR are 0.0 and mean nothing.
    """

    top_k: int
    results: tuple[EvalResult, ...]

    @property
    def answerable(self) -> tuple[EvalResult, ...]:
        """The results of the questions that have at least one expected source."""
        return tuple(result for result in self.results if result.case.expected)

    @property
    def no_answer(self) -> int:
        """How many questions have no expected source."""
        return len(self.results) - len(self.answerable)

    @property
    def no_answer_correct(self) -> int:
        """How many questions without an answer had nothing retrieved."""
        return sum(
            1 for result in self.results if not result.case.expected and not result.retrieved
        )

    @property
    def cutoffs(self) -> tuple[int, ...]:
        """The ranks recall is reported at: 1, 3 and ``top_k``, as far as ``top_k`` reaches."""
        return tuple(sorted({cutoff for cutoff in (1, 3) if cutoff < self.top_k} | {self.top_k}))

    def recall_at(self, cutoff: int) -> float:
        """Mean share of the expected sources found among the first ``cutoff`` chunks."""
        answerable = self.answerable
        if not answerable:
            return 0.0
        return sum(result.recall_at(cutoff) for result in answerable) / len(answerable)

    @property
    def recall(self) -> float:
        """Mean recall over the answerable questions (recall@k)."""
        return self.recall_at(self.top_k)

    @property
    def mrr(self) -> float:
        """Mean reciprocal rank over the answerable questions."""
        answerable = self.answerable
        if not answerable:
            return 0.0
        return sum(result.reciprocal_rank for result in answerable) / len(answerable)

    def by_kind(self) -> dict[str, EvalReport]:
        """One report per ``kind``, in order of first appearance.

        Empty when no question has a kind. Questions without one are then
        grouped under an empty string.
        """
        groups: dict[str, list[EvalResult]] = {}
        for result in self.results:
            groups.setdefault(result.case.kind, []).append(result)
        if set(groups) == {""}:
            return {}
        return {kind: EvalReport(self.top_k, tuple(items)) for kind, items in groups.items()}

    def summary(self) -> dict[str, Any]:
        """The counts and means of this report, without the per-question results.

        ``recall_at_k``, ``recall_at`` and ``mrr`` are ``None`` when no
        question has an answer.
        """
        scored = bool(self.answerable)
        return {
            "questions": len(self.results),
            "answerable": len(self.answerable),
            "recall_at_k": round(self.recall, 4) if scored else None,
            "recall_at": (
                {str(cutoff): round(self.recall_at(cutoff), 4) for cutoff in self.cutoffs}
                if scored
                else None
            ),
            "mrr": round(self.mrr, 4) if scored else None,
            "no_answer": {"questions": self.no_answer, "correct": self.no_answer_correct},
        }

    def to_dict(self) -> dict[str, Any]:
        """Serialise the report to a JSON-compatible dict."""
        kinds = {kind: report.summary() for kind, report in self.by_kind().items()}
        return {
            "top_k": self.top_k,
            **self.summary(),
            **({"by_kind": kinds} if kinds else {}),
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
        # Only a line feed ends a JSON line; a string may hold U+2028 and the like.
        lines = path.read_bytes().decode("utf-8-sig").split("\n")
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
        if not isinstance(sources, list) or not all(
            isinstance(source, str) and source for source in sources
        ):
            raise fail(
                number,
                "'sources' must be a list of file paths (an empty list for a question "
                "without an answer)",
            )
        kind = item.get("kind", "")
        if not isinstance(kind, str):
            raise fail(number, "'kind' must be a string")
        cases.append(EvalCase(question, tuple(dict.fromkeys(sources)), number, kind.strip()))
    if not cases:
        raise EvalFormatError(f"{path.as_posix()}: no questions found")
    return cases


def evaluate(
    index: DocIndex,
    cases: list[EvalCase],
    top_k: int = 4,
    *,
    min_score: float | None = None,
    retriever: Callable[[str, int], list[RetrievedChunk]] | None = None,
) -> EvalReport:
    """Search ``index`` for every question and score the results.

    ``min_score`` drops chunks with a lower BM25 score, as in
    :meth:`DocIndex.search`. It is what lets a question without an answer come
    back empty. ``retriever``, if given, does the search instead, as
    ``(question, top_k) -> hits``; this is how a hybrid search is measured.

    Raises:
        ValueError: if ``cases`` is empty or ``top_k`` is not positive.
    """
    if not cases:
        raise ValueError("there are no questions to evaluate")
    if top_k <= 0:
        raise ValueError("top_k must be a positive integer")
    results = []
    for case in cases:
        if retriever is not None:
            hits = retriever(case.question, top_k)
        else:
            hits = index.search(case.question, top_k=top_k, min_score=min_score)
        retrieved = tuple(hit.chunk.source for hit in hits)
        expected = set(case.expected)
        first_rank = next(
            (rank for rank, source in enumerate(retrieved, start=1) if source in expected), None
        )
        if expected:
            recall = len(expected.intersection(retrieved)) / len(expected)
        else:
            recall = 0.0 if retrieved else 1.0
        results.append(EvalResult(case, retrieved, first_rank, recall))
    return EvalReport(top_k=top_k, results=tuple(results))
