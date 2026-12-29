"""Local stand-ins for the two kinds of server docuquery can talk to.

Both listen on ``127.0.0.1`` on a port chosen by the system and record every
request, so a test can check what was sent and where. Nothing here reaches
another machine, and no model is involved: the "embeddings" are a hash of the
words in the text.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from collections.abc import Sequence
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

# Words the fake embedder treats as the same thing, so that a test can show a
# hybrid search finding a passage that shares no word with the query.
SYNONYMS = {"bicycle": "bike", "bicycles": "bike", "bikes": "bike", "loaf": "bread"}


def fake_vector(text: str, dimension: int = 16) -> list[float]:
    """A deterministic bag-of-words vector: every word adds 1 to a hashed position."""
    vector = [0.0] * dimension
    for word in re.findall(r"[a-z0-9]+", text.lower()):
        word = SYNONYMS.get(word, word)
        digest = hashlib.sha256(word.encode("utf-8")).digest()
        vector[digest[0] % dimension] += 1.0 if digest[1] % 2 else -1.0
    return vector


class FakeEmbedder:
    """An :class:`docuquery.embeddings.Embedder` that needs no server and counts its work."""

    def __init__(self, name: str = "fake:hash16", dimension: int = 16) -> None:
        self.name = name
        self.dimension = dimension
        self.texts: list[str] = []

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        self.texts.extend(texts)
        return [fake_vector(text, self.dimension) for text in texts]


class _Handler(BaseHTTPRequestHandler):
    server: StubServer  # type: ignore[assignment]

    def log_message(self, *args: Any) -> None:  # keep test output quiet
        pass

    def do_POST(self) -> None:  # noqa: N802 - the name http.server looks for
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length)
        try:
            body = json.loads(raw.decode("utf-8"))
        except ValueError:
            body = None
        headers = {name.lower(): value for name, value in self.headers.items()}
        self.server.requests.append({"path": self.path, "headers": headers, "body": body})
        status, reply_headers, payload = self.server.respond(self.path, headers, body)
        data = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        for name, value in reply_headers.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(data)


class StubServer(ThreadingHTTPServer):
    """A recording HTTP server on 127.0.0.1. Use it as a context manager."""

    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.requests: list[dict[str, Any]] = []
        self.status = 200
        self.reply: Any = None
        self.reply_headers: dict[str, str] = {}
        self._thread = threading.Thread(target=self.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}"

    def respond(
        self, path: str, headers: dict[str, str], body: Any
    ) -> tuple[int, dict[str, str], Any]:
        if self.reply is not None or self.status != 200:
            return self.status, self.reply_headers, self.reply if self.reply is not None else {}
        return 200, self.reply_headers, self.default_reply(path, headers, body)

    def default_reply(self, path: str, headers: dict[str, str], body: Any) -> Any:
        return {}

    def keys_seen(self) -> list[str]:
        """Every credential header value this server received."""
        seen = []
        for request in self.requests:
            for name in ("x-api-key", "authorization"):
                if name in request["headers"]:
                    seen.append(request["headers"][name])
        return seen

    def __enter__(self) -> StubServer:
        self._thread.start()
        return self

    def __exit__(self, *args: Any) -> None:
        self.shutdown()
        self.server_close()
        self._thread.join(timeout=5)


class EmbeddingsStub(StubServer):
    """Speaks the OpenAI-compatible ``POST /v1/embeddings`` format with fake vectors."""

    def __init__(self, dimension: int = 16) -> None:
        super().__init__()
        self.dimension = dimension

    def default_reply(self, path: str, headers: dict[str, str], body: Any) -> Any:
        texts = body["input"]
        data = [
            {"object": "embedding", "index": number, "embedding": fake_vector(text, self.dimension)}
            for number, text in enumerate(texts)
        ]
        # Out of order on purpose: a client has to sort by "index".
        return {"object": "list", "model": body["model"], "data": data[::-1]}


class MessagesStub(StubServer):
    """Speaks the Anthropic Messages format: ``POST /v1/messages`` gives one text block."""

    def __init__(self, text: str = "Rollbacks take five minutes [1].") -> None:
        super().__init__()
        self.text = text

    def default_reply(self, path: str, headers: dict[str, str], body: Any) -> Any:
        return {
            "id": "msg_stub_0001",
            "type": "message",
            "role": "assistant",
            "model": body["model"],
            "content": [{"type": "text", "text": self.text}],
            "stop_reason": "end_turn",
            "stop_sequence": None,
            "usage": {"input_tokens": 321, "output_tokens": 12},
        }


def error_body(kind: str, message: str) -> dict[str, Any]:
    """An error in the shape the Messages API uses."""
    return {"type": "error", "error": {"type": kind, "message": message}}
