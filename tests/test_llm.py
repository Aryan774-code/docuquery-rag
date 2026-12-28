"""Tests for the answer generators.

The Anthropic adapter is exercised only through a stub client object. Nothing
in this file touches the network or the real SDK.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from docuquery.chunking import Chunk
from docuquery.index import DocIndex, RetrievedChunk
from docuquery.llm import (
    DEFAULT_MODEL,
    NO_ANSWER,
    SYSTEM_PROMPT,
    AnthropicClient,
    ExtractiveClient,
    LLMClient,
    LLMError,
    build_user_prompt,
)
from docuquery.qa import NO_MATCH, ask


def retrieved(text: str, rank: int = 1, score: float = 1.0) -> RetrievedChunk:
    chunk = Chunk(
        id=f"doc.md#{rank}", source="doc.md", index=rank, text=text, start_line=1, end_line=3
    )
    return RetrievedChunk(chunk=chunk, score=score, rank=rank)


class StubMessages:
    """Records ``create`` calls and returns a canned response."""

    def __init__(self, response: Any = None, error: Exception | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self._response = response
        self._error = error

    def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        if self._error is not None:
            raise self._error
        return self._response


class StubSDKClient:
    """Stands in for ``anthropic.Anthropic()``."""

    def __init__(self, response: Any = None, error: Exception | None = None) -> None:
        self.messages = StubMessages(response, error)


def text_response(*texts: str, stop_reason: str = "end_turn") -> SimpleNamespace:
    return SimpleNamespace(
        content=[SimpleNamespace(type="text", text=text) for text in texts],
        stop_reason=stop_reason,
        usage=SimpleNamespace(input_tokens=120, output_tokens=30),
    )


# --- ExtractiveClient -------------------------------------------------------


def test_clients_satisfy_the_protocol():
    assert isinstance(ExtractiveClient(), LLMClient)
    assert isinstance(AnthropicClient(client=StubSDKClient()), LLMClient)


def test_extractive_returns_the_best_sentence_with_its_citation():
    contexts = [
        retrieved(
            "The cat sat on the mat. Releases go out every Tuesday morning. Dogs bark loudly."
        )
    ]
    answer = ExtractiveClient(max_sentences=1).answer("When do releases go out?", contexts)
    assert answer == "Releases go out every Tuesday morning. [1]"


def test_extractive_cites_the_rank_of_the_source_chunk():
    contexts = [
        retrieved("Nothing useful is written in this passage.", rank=1, score=2.0),
        retrieved("The upload limit is fifty megabytes per file.", rank=2, score=1.0),
    ]
    answer = ExtractiveClient(max_sentences=1).answer("What is the upload limit?", contexts)
    assert answer.endswith("[2]")


def test_extractive_limits_and_deduplicates_sentences():
    sentence = "Rollback takes four minutes in total."
    contexts = [retrieved(sentence, rank=1, score=2.0), retrieved(sentence, rank=2, score=1.0)]
    answer = ExtractiveClient(max_sentences=3).answer("How long does rollback take?", contexts)
    assert answer.splitlines() == [f"{sentence} [1]"]


def test_extractive_skips_headings_and_short_fragments():
    contexts = [retrieved("# Rollback\n\nA rollback restores the last healthy build quickly.")]
    answer = ExtractiveClient().answer("rollback", contexts)
    assert answer == "A rollback restores the last healthy build quickly. [1]"


def test_extractive_does_not_echo_questions_found_in_the_text():
    contexts = [retrieved("Where are the logs stored? Logs are stored in the central log store.")]
    answer = ExtractiveClient().answer("Where are the logs stored?", contexts)
    assert answer == "Logs are stored in the central log store. [1]"


def test_extractive_reports_when_nothing_matches():
    contexts = [retrieved("Completely unrelated words live in this passage.")]
    assert ExtractiveClient().answer("quantum physics", contexts) == NO_ANSWER
    assert ExtractiveClient().answer("the of and", contexts) == NO_ANSWER
    assert ExtractiveClient().answer("anything", []) == NO_ANSWER


def test_extractive_rejects_non_positive_sentence_count():
    with pytest.raises(ValueError):
        ExtractiveClient(max_sentences=0)


# --- AnthropicClient (stub only) -------------------------------------------


def test_prompt_lists_numbered_sources_then_the_question():
    prompt = build_user_prompt("Why?", [retrieved("First.", rank=1), retrieved("Second.", rank=2)])
    assert prompt.index("[1] doc.md:1-3\nFirst.") < prompt.index("[2] doc.md:1-3\nSecond.")
    assert prompt.endswith("Question: Why?")


def test_anthropic_client_sends_one_messages_request():
    sdk = StubSDKClient(text_response("Releases ship on Tuesday [1]."))
    client = AnthropicClient(model="test-model", client=sdk, max_tokens=256)
    contexts = [retrieved("Releases go out every Tuesday.")]

    assert client.answer("When do releases ship?", contexts) == "Releases ship on Tuesday [1]."

    assert len(sdk.messages.calls) == 1
    call = sdk.messages.calls[0]
    assert call["model"] == "test-model"
    assert call["max_tokens"] == 256
    assert call["system"] == SYSTEM_PROMPT
    assert call["messages"] == [
        {"role": "user", "content": build_user_prompt("When do releases ship?", contexts)}
    ]
    assert client.last_usage == {"input_tokens": 120, "output_tokens": 30}


def test_anthropic_client_joins_text_blocks_and_ignores_other_block_types():
    response = SimpleNamespace(
        content=[
            SimpleNamespace(type="thinking", thinking=""),
            SimpleNamespace(type="text", text="Part one. "),
            SimpleNamespace(type="text", text="Part two."),
        ],
        stop_reason="end_turn",
        usage=None,
    )
    client = AnthropicClient(client=StubSDKClient(response))
    assert client.answer("q", [retrieved("context")]) == "Part one. Part two."
    assert client.last_usage is None


def test_model_defaults_to_the_documented_default(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("DOCUQUERY_MODEL", raising=False)
    assert AnthropicClient(client=StubSDKClient()).model == DEFAULT_MODEL


def test_model_is_read_from_the_environment(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("DOCUQUERY_MODEL", "model-from-env")
    assert AnthropicClient(client=StubSDKClient()).model == "model-from-env"
    assert AnthropicClient(model="explicit", client=StubSDKClient()).model == "explicit"


def test_refusal_is_reported_as_an_error():
    client = AnthropicClient(client=StubSDKClient(text_response(stop_reason="refusal")))
    with pytest.raises(LLMError, match="declined"):
        client.answer("q", [retrieved("context")])


def test_empty_reply_is_reported_as_an_error():
    client = AnthropicClient(client=StubSDKClient(text_response()))
    with pytest.raises(LLMError, match="no text"):
        client.answer("q", [retrieved("context")])


def test_sdk_failures_are_wrapped():
    client = AnthropicClient(client=StubSDKClient(error=ConnectionError("network down")))
    with pytest.raises(LLMError, match="ConnectionError: network down"):
        client.answer("q", [retrieved("context")])


def test_missing_api_key_fails_before_any_sdk_use(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(LLMError, match="ANTHROPIC_API_KEY is not set"):
        AnthropicClient()


# --- ask() pipeline ---------------------------------------------------------


def test_ask_returns_answer_with_sources(index: DocIndex):
    answer = ask(index, "How many hours of sunlight do tomatoes need?", ExtractiveClient())
    assert "six hours" in answer.text
    assert answer.sources[0].chunk.source == "garden.md"
    assert answer.client == "extractive"
    payload = answer.to_dict()
    assert payload["sources"][0]["citation"].startswith("garden.md:")


def test_ask_does_not_call_the_client_when_nothing_is_retrieved(index: DocIndex):
    sdk = StubSDKClient(text_response("should not be used"))
    answer = ask(index, "quantum chromodynamics", AnthropicClient(client=sdk))
    assert answer.text == NO_MATCH
    assert answer.sources == []
    assert sdk.messages.calls == []


def test_prompt_names_the_section_of_a_source():
    chunk = Chunk(
        "doc.md#1", "doc.md", 1, "It takes four minutes.", 9, 9, heading="Guide > Rollback"
    )
    prompt = build_user_prompt("How long?", [RetrievedChunk(chunk=chunk, score=1.0, rank=1)])
    assert "[1] doc.md:9 (Guide > Rollback)\nIt takes four minutes." in prompt
