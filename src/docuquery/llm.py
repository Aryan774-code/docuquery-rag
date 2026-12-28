"""Answer generation behind a small ``LLMClient`` protocol.

Two implementations ship with the package:

* :class:`ExtractiveClient` - offline and deterministic. It returns the
  sentences from the retrieved chunks that share the most terms with the
  question. This is the default.
* :class:`AnthropicClient` - an optional thin adapter over the official
  ``anthropic`` SDK Messages API. It is only imported when requested.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from typing import Any, Protocol, runtime_checkable

from docuquery.index import RetrievedChunk
from docuquery.text import split_sentences, tokenize

DEFAULT_MODEL = "claude-sonnet-5-6"
MODEL_ENV_VAR = "DOCUQUERY_MODEL"
API_KEY_ENV_VAR = "ANTHROPIC_API_KEY"

SYSTEM_PROMPT = (
    "You answer questions using only the numbered sources provided by the user. "
    "Cite the sources you rely on inline with their number in square brackets, "
    "for example [1]. If the sources do not contain the answer, say that plainly "
    "instead of guessing. Keep the answer short."
)

NO_ANSWER = "No sentence in the retrieved passages matches the question."


class LLMError(RuntimeError):
    """Raised when an LLM client cannot produce an answer."""


@runtime_checkable
class LLMClient(Protocol):
    """Anything that can turn a question and retrieved chunks into an answer."""

    name: str

    def answer(self, question: str, contexts: Sequence[RetrievedChunk]) -> str:
        """Return an answer to ``question`` grounded in ``contexts``."""
        ...


class ExtractiveClient:
    """Offline answerer that quotes the best-matching sentences verbatim.

    Each sentence is scored by the fraction of distinct question terms it
    contains, plus a small bonus for coming from a higher-ranked chunk.
    Sentences with no overlap are never returned, and neither are very short
    fragments (headings) or sentences that are themselves questions.
    """

    name = "extractive"

    def __init__(self, max_sentences: int = 3, min_words: int = 4) -> None:
        if max_sentences <= 0:
            raise ValueError("max_sentences must be positive")
        self.max_sentences = max_sentences
        self.min_words = min_words

    def answer(self, question: str, contexts: Sequence[RetrievedChunk]) -> str:
        """Return up to ``max_sentences`` cited sentences, one per line."""
        query_terms = set(tokenize(question))
        if not query_terms or not contexts:
            return NO_ANSWER
        top_score = max(context.score for context in contexts) or 1.0

        candidates: list[tuple[float, int, int, str]] = []
        seen: set[str] = set()
        for context in contexts:
            for position, sentence in enumerate(split_sentences(context.chunk.text)):
                if len(sentence.split()) < self.min_words or sentence.endswith("?"):
                    continue
                key = sentence.lower()
                if key in seen:
                    continue
                seen.add(key)
                overlap = len(query_terms & set(tokenize(sentence)))
                if overlap == 0:
                    continue
                score = overlap / len(query_terms) + 0.1 * (context.score / top_score)
                candidates.append((score, context.rank, position, sentence))

        if not candidates:
            return NO_ANSWER
        candidates.sort(key=lambda item: (-item[0], item[1], item[2]))
        return "\n".join(
            f"{sentence} [{rank}]" for _, rank, _, sentence in candidates[: self.max_sentences]
        )


def build_user_prompt(question: str, contexts: Sequence[RetrievedChunk]) -> str:
    """Format the retrieved chunks and the question as one user message.

    Each source is introduced by its number, its citation and, if it has one,
    the heading path it sits under.
    """
    blocks = []
    for context in contexts:
        chunk = context.chunk
        section = f" ({chunk.heading})" if chunk.heading else ""
        blocks.append(f"[{context.rank}] {chunk.citation}{section}\n{chunk.text}")
    return "Sources:\n\n" + "\n\n".join(blocks) + f"\n\nQuestion: {question}"


class AnthropicClient:
    """Thin adapter over ``anthropic.Anthropic().messages.create``.

    The model comes from the ``model`` argument, then the ``DOCUQUERY_MODEL``
    environment variable, then :data:`DEFAULT_MODEL`. When no ``client`` is
    injected, the API key is read from ``ANTHROPIC_API_KEY`` and passed to the
    SDK explicitly; a missing key is an error rather than a silent fallback.

    After each call, :attr:`last_usage` holds the input and output token counts
    reported by the API so callers can show what the request cost.
    """

    name = "anthropic"

    def __init__(
        self,
        model: str | None = None,
        client: Any | None = None,
        max_tokens: int = 4096,
    ) -> None:
        self.model = model or os.environ.get(MODEL_ENV_VAR) or DEFAULT_MODEL
        self.max_tokens = max_tokens
        self.last_usage: dict[str, int] | None = None
        self._client = client if client is not None else self._create_sdk_client()

    @staticmethod
    def _create_sdk_client() -> Any:
        api_key = os.environ.get(API_KEY_ENV_VAR)
        if not api_key:
            raise LLMError(f"{API_KEY_ENV_VAR} is not set; it is required for --llm anthropic")
        try:
            import anthropic
        except ImportError as exc:
            raise LLMError(
                "the 'anthropic' package is not installed; "
                'install it with: pip install "docuquery-rag[anthropic]"'
            ) from exc
        return anthropic.Anthropic(api_key=api_key)

    def answer(self, question: str, contexts: Sequence[RetrievedChunk]) -> str:
        """Send the question and sources to the Messages API and return the text reply."""
        try:
            response = self._client.messages.create(
                model=self.model,
                max_tokens=self.max_tokens,
                system=SYSTEM_PROMPT,
                messages=[{"role": "user", "content": build_user_prompt(question, contexts)}],
            )
        except Exception as exc:  # the SDK's error types are only known when it is installed
            raise LLMError(f"Anthropic request failed: {type(exc).__name__}: {exc}") from exc

        usage = getattr(response, "usage", None)
        if usage is not None:
            self.last_usage = {
                "input_tokens": int(getattr(usage, "input_tokens", 0) or 0),
                "output_tokens": int(getattr(usage, "output_tokens", 0) or 0),
            }

        if getattr(response, "stop_reason", None) == "refusal":
            raise LLMError("the model declined to answer this request")
        text = "".join(
            block.text for block in response.content if getattr(block, "type", None) == "text"
        ).strip()
        if not text:
            raise LLMError("the model returned no text")
        return text
