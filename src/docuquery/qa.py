"""The retrieve-then-answer pipeline."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from docuquery.index import DocIndex, RetrievedChunk
from docuquery.llm import LLMClient

NO_MATCH = "No indexed passage matches the question."


@dataclass(frozen=True, slots=True)
class Answer:
    """An answer together with the retrieved chunks it was generated from.

    ``truncated`` is true when the client reports that the reply was cut off
    before it was finished, and ``stop_reason`` is the reason the client gives
    for stopping (``None`` for clients that have none).
    """

    question: str
    text: str
    sources: list[RetrievedChunk]
    client: str
    truncated: bool = False
    stop_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialise the answer and its sources to a JSON-compatible dict."""
        return {
            "question": self.question,
            "answer": self.text,
            "client": self.client,
            "truncated": self.truncated,
            "stop_reason": self.stop_reason,
            "sources": [source.to_dict() for source in self.sources],
        }


def ask(
    index: DocIndex,
    question: str,
    client: LLMClient,
    top_k: int = 4,
    *,
    sources: Sequence[str] = (),
    min_score: float | None = None,
) -> Answer:
    """Retrieve the ``top_k`` best chunks for ``question`` and ask ``client`` to answer.

    ``sources`` and ``min_score`` narrow the retrieval as in
    :meth:`DocIndex.search`. When nothing is retrieved the client is not called
    at all, so an empty result never costs an API request.
    """
    hits = index.search(question, top_k=top_k, sources=sources, min_score=min_score)
    if not hits:
        return Answer(question=question, text=NO_MATCH, sources=[], client=client.name)
    text = client.answer(question, hits)
    stop_reason = getattr(client, "last_stop_reason", None)
    return Answer(
        question=question,
        text=text,
        sources=hits,
        client=client.name,
        truncated=bool(getattr(client, "last_truncated", False)),
        stop_reason=stop_reason if isinstance(stop_reason, str) else None,
    )
