"""Okapi BM25 ranking over an in-memory inverted index.

Scoring, for a query term ``t`` and document ``d``::

    idf(t)      = ln(1 + (N - df(t) + 0.5) / (df(t) + 0.5))
    score(t, d) = idf(t) * tf(t, d) * (k1 + 1)
                  / (tf(t, d) + k1 * (1 - b + b * len(d) / avgdl))

The ``1 +`` inside the logarithm keeps idf non-negative even for terms that
occur in more than half of the documents.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from typing import Any


class BM25Index:
    """Inverted index with BM25 scoring.

    Documents are identified by the integer returned from :meth:`add`
    (0, 1, 2, ... in insertion order).
    """

    def __init__(self, k1: float = 1.5, b: float = 0.75) -> None:
        if not math.isfinite(k1) or k1 < 0:
            raise ValueError("k1 must be a non-negative finite number")
        if not 0.0 <= b <= 1.0:
            raise ValueError("b must be between 0 and 1")
        self.k1 = k1
        self.b = b
        self.postings: dict[str, dict[int, int]] = {}
        self.doc_lengths: list[int] = []
        self._total_length = 0

    def __len__(self) -> int:
        return len(self.doc_lengths)

    @property
    def average_length(self) -> float:
        """Mean number of terms per document (0.0 for an empty index)."""
        if not self.doc_lengths:
            return 0.0
        return self._total_length / len(self.doc_lengths)

    def add(self, tokens: Iterable[str]) -> int:
        """Add one tokenised document and return its integer id."""
        return self.add_counts(Counter(tokens))

    def add_counts(self, counts: Mapping[str, int]) -> int:
        """Add one document given as term frequencies and return its integer id."""
        doc_id = len(self.doc_lengths)
        length = sum(counts.values())
        self.doc_lengths.append(length)
        self._total_length += length
        for term, frequency in counts.items():
            self.postings.setdefault(term, {})[doc_id] = frequency
        return doc_id

    def term_counts(self) -> list[dict[str, int]]:
        """Return the term frequencies of every document, in id order."""
        counts: list[dict[str, int]] = [{} for _ in self.doc_lengths]
        for term, postings in self.postings.items():
            for doc_id, frequency in postings.items():
                counts[doc_id][term] = frequency
        return counts

    def idf(self, term: str) -> float:
        """Inverse document frequency of ``term`` (0.0 if it is not indexed)."""
        document_frequency = len(self.postings.get(term, ()))
        if document_frequency == 0:
            return 0.0
        total = len(self.doc_lengths)
        return math.log(1.0 + (total - document_frequency + 0.5) / (document_frequency + 0.5))

    def scores(self, query_tokens: Sequence[str]) -> dict[int, float]:
        """Return BM25 scores for every document matching at least one query term.

        Repeated query terms are counted once.
        """
        average = self.average_length
        results: dict[int, float] = {}
        for term in dict.fromkeys(query_tokens):
            postings = self.postings.get(term)
            if not postings:
                continue
            idf = self.idf(term)
            for doc_id, frequency in postings.items():
                ratio = self.doc_lengths[doc_id] / average if average else 0.0
                norm = self.k1 * (1.0 - self.b + self.b * ratio)
                # Divide first: frequency * (k1 + 1) alone can overflow for a huge k1.
                gain = idf * (frequency / (frequency + norm)) * (self.k1 + 1.0)
                results[doc_id] = results.get(doc_id, 0.0) + gain
        return results

    def search(self, query_tokens: Sequence[str], top_k: int = 5) -> list[tuple[int, float]]:
        """Return up to ``top_k`` ``(doc_id, score)`` pairs, best first.

        Ties are broken by ascending document id so results are deterministic.
        """
        if top_k <= 0:
            return []
        ranked = sorted(self.scores(query_tokens).items(), key=lambda item: (-item[1], item[0]))
        return ranked[:top_k]

    def to_dict(self) -> dict[str, Any]:
        """Serialise the index to a JSON-compatible dict."""
        return {
            "k1": self.k1,
            "b": self.b,
            "doc_lengths": self.doc_lengths,
            "postings": {
                term: [[doc_id, frequency] for doc_id, frequency in sorted(docs.items())]
                for term, docs in sorted(self.postings.items())
            },
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> BM25Index:
        """Rebuild an index from :meth:`to_dict` output.

        Raises:
            ValueError: if ``k1`` or ``b`` is out of range or not a finite
                number, or the postings do not add up to the stored lengths.
        """
        index = cls(k1=float(data["k1"]), b=float(data["b"]))
        index.doc_lengths = [int(length) for length in data["doc_lengths"]]
        if any(length < 0 for length in index.doc_lengths):
            raise ValueError("a document length is negative")
        index._total_length = sum(index.doc_lengths)
        index.postings = {
            term: {int(doc_id): int(frequency) for doc_id, frequency in pairs}
            for term, pairs in data["postings"].items()
        }
        lengths = [0] * len(index.doc_lengths)
        for postings in index.postings.values():
            for doc_id, frequency in postings.items():
                if not 0 <= doc_id < len(lengths) or frequency <= 0:
                    raise ValueError(f"invalid posting for document {doc_id}")
                lengths[doc_id] += frequency
        if lengths != index.doc_lengths:
            raise ValueError("document lengths do not match the postings")
        return index
