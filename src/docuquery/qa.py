"""The retrieve-then-answer pipeline."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from docuquery.index import DocIndex, RetrievedChunk
from docuquery.llm import LLMClient

NO_MATCH = "No indexed passage matches the question."


@dataclass(frozen=True, slots=True)
class Answer:
    """An answer together with the retrieved chunks it was generated from."""

    question: str
    text: str
    sources: list[RetrievedChunk]
    client: str

    def to_dict(self) -> dict[str, Any]:
        """Serialise the answer and its sources to a JSON-compatible dict."""
        return {
            "question": self.question,
            "answer": self.text,
            "client": self.client,
            "sources": [
                {
                    "rank": source.rank,
                    "score": round(source.score, 4),
                    "citation": source.chunk.citation,
                    "chunk_id": source.chunk.id,
                    "text": source.chunk.text,
                }
                for source in self.sources
            ],
        }


def ask(index: DocIndex, question: str, client: LLMClient, top_k: int = 4) -> Answer:
    """Retrieve the ``top_k`` best chunks for ``question`` and ask ``client`` to answer.

    When nothing is retrieved the client is not called at all, so an empty
    result never costs an API request.
    """
    sources = index.search(question, top_k=top_k)
    if not sources:
        return Answer(question=question, text=NO_MATCH, sources=[], client=client.name)
    return Answer(
        question=question,
        text=client.answer(question, sources),
        sources=sources,
        client=client.name,
    )
