"""The retrieve-then-answer pipeline."""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from docuquery.index import DocIndex, RetrievedChunk
from docuquery.llm import LLMClient

NO_MATCH = "No indexed passage matches the question."

# "[2]", "[1, 3]" and "[1][2]": the forms the answerers use to cite sources.
_CITATION_RE = re.compile(r"\[(\d{1,4}(?:\s*,\s*\d{1,4})*)\]")

Retriever = Callable[[str, int], list[RetrievedChunk]]
"""A search to use in place of :meth:`DocIndex.search`: ``(question, top_k) -> hits``."""


def cited_ranks(text: str, ranks: Sequence[int]) -> list[int]:
    """Return the members of ``ranks`` that ``text`` cites in square brackets, ascending."""
    known = set(ranks)
    found = {
        int(number)
        for group in _CITATION_RE.findall(text)
        for number in group.split(",")
    }
    return sorted(found & known)


@dataclass(frozen=True, slots=True)
class Answer:
    """An answer together with the retrieved chunks it was generated from.

    ``truncated`` is true when the client reports that the reply was cut off
    before it was finished, and ``stop_reason`` is the reason the client gives
    for stopping (``None`` for clients that have none). ``usage`` holds the
    token counts the client reports, if any. ``mode`` is ``"bm25"`` or
    ``"hybrid"``, the kind of search that found the sources. ``used`` holds the
    ranks of the sources the client says it used; ``None`` if it does not say.
    """

    question: str
    text: str
    sources: list[RetrievedChunk]
    client: str
    truncated: bool = False
    stop_reason: str | None = None
    usage: dict[str, int] | None = None
    mode: str = "bm25"
    used: tuple[int, ...] | None = None

    @property
    def cited(self) -> list[RetrievedChunk]:
        """The sources the answer rests on, best first.

        They are the ones in ``used``, or else those whose number the text
        cites, such as ``[2]``.
        """
        ranks: Sequence[int] | None = self.used
        if ranks is None:
            ranks = cited_ranks(self.text, [source.rank for source in self.sources])
        return [source for source in self.sources if source.rank in ranks]

    def to_dict(self) -> dict[str, Any]:
        """Serialise the answer and its sources to a JSON-compatible dict."""
        return {
            "question": self.question,
            "answer": self.text,
            "client": self.client,
            "truncated": self.truncated,
            "stop_reason": self.stop_reason,
            "usage": self.usage,
            "mode": self.mode,
            "sources": [source.to_dict() for source in self.sources],
            "cited": [source.to_dict() for source in self.cited],
        }


def ask(
    index: DocIndex,
    question: str,
    client: LLMClient,
    top_k: int = 4,
    *,
    sources: Sequence[str] = (),
    min_score: float | None = None,
    retriever: Retriever | None = None,
    mode: str = "bm25",
) -> Answer:
    """Retrieve the ``top_k`` best chunks for ``question`` and ask ``client`` to answer.

    ``sources`` and ``min_score`` narrow the retrieval as in
    :meth:`DocIndex.search`. When nothing is retrieved the client is not called
    at all, so an empty result never costs an API request.

    ``retriever``, if given, does the search instead (``sources`` and
    ``min_score`` are then its business), and ``mode`` names it in the answer.
    """
    if retriever is not None:
        hits = retriever(question, top_k)
    else:
        hits = index.search(question, top_k=top_k, sources=sources, min_score=min_score)
    if not hits:
        return Answer(question=question, text=NO_MATCH, sources=[], client=client.name, mode=mode)
    text = client.answer(question, hits)
    stop_reason = getattr(client, "last_stop_reason", None)
    usage = getattr(client, "last_usage", None)
    used = getattr(client, "last_cited", None)
    return Answer(
        question=question,
        text=text,
        sources=hits,
        client=client.name,
        truncated=bool(getattr(client, "last_truncated", False)),
        stop_reason=stop_reason if isinstance(stop_reason, str) else None,
        usage=dict(usage) if isinstance(usage, dict) else None,
        mode=mode,
        used=used if isinstance(used, tuple) else None,
    )
