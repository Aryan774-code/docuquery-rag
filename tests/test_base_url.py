"""The Claude client can be pointed at another address, and the key only goes there.

The real ``anthropic`` SDK is used against a stub on 127.0.0.1 that speaks the
Messages format (see ``stubs.py``). No request leaves this machine. The tests
that need the SDK are skipped when it is not installed; the ones with a fake
module always run.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from stubs import MessagesStub, error_body

from docuquery import answer_question, llm
from docuquery.cli import main
from docuquery.llm import AnthropicClient, LLMError

KEY = "sk-ant-test-0000-not-a-real-key"


@pytest.fixture
def index_path(docs_dir: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> Path:
    path = tmp_path / "index.json"
    assert main(["index", str(docs_dir), "--index", str(path)]) == 0
    capsys.readouterr()
    return path


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        llm.API_KEY_ENV_VAR,
        llm.BASE_URL_ENV_VAR,
        llm.MODEL_ENV_VAR,
        llm.TIMEOUT_ENV_VAR,
        "ANTHROPIC_AUTH_TOKEN",
        "ANTHROPIC_PROFILE",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "http_proxy",
        "https_proxy",
        "all_proxy",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")


# --- with a fake SDK module: always runs ------------------------------------


class _FakeSDK(ModuleType):
    def __init__(self, *, with_http_client: bool = True) -> None:
        super().__init__("anthropic")
        self.created: list[dict[str, Any]] = []
        if with_http_client:
            self.DefaultHttpxClient = lambda **options: ("http-client", options)

    def Anthropic(self, **options: Any) -> Any:  # noqa: N802 - the SDK's name
        self.created.append(options)
        return object()


def test_no_base_url_leaves_the_sdk_default_alone(monkeypatch: pytest.MonkeyPatch):
    sdk = _FakeSDK()
    monkeypatch.setitem(sys.modules, "anthropic", sdk)
    monkeypatch.setenv(llm.API_KEY_ENV_VAR, KEY)
    client = AnthropicClient()
    assert client.base_url is None
    assert "base_url" not in sdk.created[0]
    assert sdk.created[0]["api_key"] == KEY


def test_base_url_comes_from_the_argument_then_the_environment(monkeypatch: pytest.MonkeyPatch):
    sdk = _FakeSDK()
    monkeypatch.setitem(sys.modules, "anthropic", sdk)
    monkeypatch.setenv(llm.API_KEY_ENV_VAR, KEY)
    monkeypatch.setenv(llm.BASE_URL_ENV_VAR, "http://127.0.0.1:9001")
    assert AnthropicClient().base_url == "http://127.0.0.1:9001"
    assert AnthropicClient(base_url="http://127.0.0.1:9002").base_url == "http://127.0.0.1:9002"
    assert [made["base_url"] for made in sdk.created] == [
        "http://127.0.0.1:9001",
        "http://127.0.0.1:9002",
    ]


def test_the_sdk_client_is_told_not_to_follow_redirects(monkeypatch: pytest.MonkeyPatch):
    sdk = _FakeSDK()
    monkeypatch.setitem(sys.modules, "anthropic", sdk)
    monkeypatch.setenv(llm.API_KEY_ENV_VAR, KEY)
    AnthropicClient(base_url="http://127.0.0.1:9001")
    assert sdk.created[0]["http_client"] == ("http-client", {"follow_redirects": False})


def test_an_sdk_without_the_http_client_helper_still_works(monkeypatch: pytest.MonkeyPatch):
    sdk = _FakeSDK(with_http_client=False)
    monkeypatch.setitem(sys.modules, "anthropic", sdk)
    monkeypatch.setenv(llm.API_KEY_ENV_VAR, KEY)
    AnthropicClient(base_url="http://127.0.0.1:9001")
    assert "http_client" not in sdk.created[0]


def test_a_missing_sdk_is_reported_with_the_install_command(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setitem(sys.modules, "anthropic", None)
    monkeypatch.setenv(llm.API_KEY_ENV_VAR, KEY)
    with pytest.raises(LLMError, match=r"pip install \"docuquery-rag\[anthropic\]\""):
        AnthropicClient()


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ("ftp://127.0.0.1", "must be an http:// or https:// address"),
        ("127.0.0.1:8080", "must be an http:// or https:// address"),
        ("http://", "must be an http:// or https:// address"),
        ("http://user:secret@127.0.0.1:8080", "must not contain a user name or password"),
        ("http://127.0.0.1:port", "is not a valid address"),
    ],
)
def test_a_bad_base_url_is_refused(value: str, message: str, monkeypatch: pytest.MonkeyPatch):
    with pytest.raises(LLMError, match=message) as argument_error:
        AnthropicClient(base_url=value, client=object())
    assert "secret" not in str(argument_error.value)
    monkeypatch.setenv(llm.BASE_URL_ENV_VAR, value)
    with pytest.raises(LLMError, match=llm.BASE_URL_ENV_VAR) as environment_error:
        AnthropicClient(client=object())
    assert "secret" not in str(environment_error.value)


def test_cli_refuses_a_bad_base_url_before_anything_is_sent(
    index_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv(llm.API_KEY_ENV_VAR, KEY)
    code = main(["ask", "bread", "--index", str(index_path), "--llm", "anthropic",
                 "--base-url", "localhost:8080"])
    captured = capsys.readouterr()
    assert code == 2
    assert "--base-url must be an http:// or https:// address" in captured.err
    assert captured.out == ""


def test_cli_reports_a_bad_base_url_from_the_environment(
    index_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv(llm.API_KEY_ENV_VAR, KEY)
    monkeypatch.setenv(llm.BASE_URL_ENV_VAR, "not a url")
    code = main(["ask", "bread", "--index", str(index_path), "--llm", "anthropic"])
    assert code == 1
    assert "ANTHROPIC_BASE_URL must be an http:// or https:// address" in capsys.readouterr().err


# --- with the real SDK against the local stub --------------------------------


@pytest.fixture
def sdk() -> Any:
    return pytest.importorskip("anthropic")


def _ask(index_path: Path, *extra: str) -> list[str]:
    return ["ask", "How long do I bake the loaf?", "--index", str(index_path),
            "--llm", "anthropic", "--timeout", "10", *extra]


def test_the_request_goes_to_the_base_url_option_in_the_messages_format(
    sdk: Any, index_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv(llm.API_KEY_ENV_VAR, KEY)
    with MessagesStub("Bake it for forty minutes [1].") as stub:
        code = main(_ask(index_path, "--base-url", stub.url, "--json"))
    captured = capsys.readouterr()
    assert code == 0, captured.err
    reply = json.loads(captured.out)
    assert reply["answer"] == "Bake it for forty minutes [1]."
    assert reply["client"] == "anthropic"
    assert reply["stop_reason"] == "end_turn"
    assert reply["usage"] == {"input_tokens": 321, "output_tokens": 12}
    assert [passage["rank"] for passage in reply["cited"]] == [1]
    assert "usage: 321 input tokens, 12 output tokens" in captured.err

    (request,) = stub.requests
    assert request["path"] == "/v1/messages"
    assert "anthropic-version" in request["headers"]
    body = request["body"]
    assert body["model"] == llm.DEFAULT_MODEL
    assert body["max_tokens"] == llm.DEFAULT_MAX_TOKENS
    assert isinstance(body["system"], str) and body["system"].startswith(llm.SYSTEM_PROMPT)
    assert [message["role"] for message in body["messages"]] == ["user"]
    assert "How long do I bake the loaf?" in body["messages"][0]["content"]
    # The key arrives in one of the two headers the API accepts.
    assert stub.keys_seen() in ([KEY], [f"Bearer {KEY}"])


def test_the_environment_variable_sets_the_address_and_the_option_wins(
    sdk: Any, index_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv(llm.API_KEY_ENV_VAR, KEY)
    with MessagesStub() as from_environment, MessagesStub() as from_option:
        monkeypatch.setenv(llm.BASE_URL_ENV_VAR, from_environment.url)
        assert main(_ask(index_path)) == 0
        assert len(from_environment.requests) == 1 and not from_option.requests

        assert main(_ask(index_path, "--base-url", from_option.url)) == 0
        # The second request, and its key, went to the option's address only.
        assert len(from_environment.requests) == 1
        assert len(from_option.requests) == 1
        assert len(from_option.keys_seen()) == 1
    capsys.readouterr()


def test_the_key_is_not_carried_along_a_redirect(
    sdk: Any, index_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv(llm.API_KEY_ENV_VAR, KEY)
    with MessagesStub() as configured, MessagesStub() as elsewhere:
        configured.status = 307
        configured.reply_headers = {"Location": f"{elsewhere.url}/v1/messages"}
        code = main(_ask(index_path, "--base-url", configured.url))
        assert code == 1
        assert len(configured.requests) == 1
        assert elsewhere.requests == []
    assert "Anthropic request failed" in capsys.readouterr().err


def test_a_server_that_echoes_the_key_does_not_get_it_into_the_error(
    sdk: Any, index_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv(llm.API_KEY_ENV_VAR, KEY)
    with MessagesStub() as stub:
        stub.status = 401
        stub.reply = error_body("authentication_error", f"invalid x-api-key: {KEY}")
        code = main(_ask(index_path, "--base-url", stub.url, "--json"))
    captured = capsys.readouterr()
    assert code == 1
    assert captured.out == ""
    assert "Anthropic request failed" in captured.err
    assert "authentication_error" in captured.err
    assert KEY not in captured.err
    assert "***" in captured.err


def test_the_python_entry_point_takes_a_client_with_a_base_url(
    sdk: Any, index_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv(llm.API_KEY_ENV_VAR, KEY)
    with MessagesStub("Forty minutes [1].") as stub:
        client = AnthropicClient(base_url=stub.url, timeout=10)
        reply = answer_question(index_path, "How long do I bake the loaf?", client=client)
    assert reply["answer"] == "Forty minutes [1]."
    assert reply["client"] == "anthropic"
    assert len(stub.requests) == 1
