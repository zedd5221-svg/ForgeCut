"""Stands in for the AI services: a small web server on this PC that answers in the way of each of them."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import keyring.backend

KEY = "test-key-12345"


class MemoryKeys(keyring.backend.KeyringBackend):
    """Instead of the password store of Windows."""

    priority = 1

    def __init__(self):
        super().__init__()
        self.kept = {}

    def get_password(self, service, username):
        return self.kept.get((service, username))

    def set_password(self, service, username, password):
        self.kept[service, username] = password

    def delete_password(self, service, username):
        del self.kept[service, username]


class FakeAI:
    """`answers` are sent one after another; the last one stays. An answer is text, or a status with an error."""

    def __init__(self):
        self.answers: list = ["{}"]
        self.asked: list[dict] = []  # the bodies
        self.paths: list[str] = []
        self.seen_headers: list[dict] = []
        self.strict = True  # whether it knows how to promise the form of an answer
        self.wait = threading.Event()  # an answer waits for this
        self.wait.set()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                fake.get(self)

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.post(self, body)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def close(self):
        self.wait.set()
        self.server.shutdown()
        self.server.server_close()

    def _send(self, to, status, body, kind="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        to.send_response(status)
        to.send_header("Content-Type", kind)
        to.send_header("Content-Length", str(len(data)))
        to.end_headers()
        to.wfile.write(data)

    def _key(self, headers) -> str:
        return headers.get("x-api-key") or headers.get("x-goog-api-key") or headers.get("Authorization", "").removeprefix("Bearer ")

    def get(self, to):
        self.paths.append(to.path)
        self.seen_headers.append(dict(to.headers))
        if self._key(to.headers) not in (KEY, "") or (self._key(to.headers) == "" and "/local" not in to.path):
            self._send(to, 401, {"error": {"message": "Incorrect API key provided", "type": "invalid_request_error", "code": "invalid_api_key"}})
        elif "/gemini" in to.path:
            second = "pageToken" in to.path
            found = [{"name": "models/gem-2" if second else "models/gem-1", "displayName": "Gem", "supportedGenerationMethods": ["generateContent"], "outputTokenLimit": 5000},
                     {"name": "models/text-embedding", "supportedGenerationMethods": ["embedContent"]}]  # fmt: skip
            self._send(to, 200, {"models": found} | ({} if second else {"nextPageToken": "more"}))
        elif "/claude" in to.path:
            found = {"type": "model", "id": "claude-test-1", "display_name": "Claude Test 1", "created_at": "2026-01-01T00:00:00Z", "max_tokens": 64000, "max_input_tokens": 200000}
            self._send(to, 200, {"data": [found], "has_more": False, "first_id": "claude-test-1", "last_id": "claude-test-1"})
        else:
            found = [{"id": "model-b", "architecture": {"input_modalities": ["text", "image"]}}, {"id": "model-a"}, {"id": "text-embedding-3"}]
            self._send(to, 200, {"data": found})

    def post(self, to, body):
        self.paths.append(to.path)
        self.asked.append(body)
        self.seen_headers.append(dict(to.headers))
        self.wait.wait(20)
        if not self.strict and ("response_format" in body or "output_config" in body or "responseJsonSchema" in body.get("generationConfig", {})):
            self._send(to, 400, {"error": {"message": "response_format json_schema is not supported by this model"}})
            return
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(answer, tuple):
            self._send(to, answer[0], answer[1])
            return
        text = answer if isinstance(answer, str) else json.dumps(answer)
        pieces = [text[n : n + 40] for n in range(0, len(text), 40)] or [""]
        if "/gemini" in to.path:
            events = [{"candidates": [{"content": {"parts": [{"text": p}]}}]} for p in pieces]
            events.append({"candidates": [{"finishReason": "STOP"}], "usageMetadata": {"promptTokenCount": 900, "candidatesTokenCount": 60, "thoughtsTokenCount": 40}})
            data = "".join(f"data: {json.dumps(e)}\r\n\r\n" for e in events)
        elif "/claude" in to.path:
            start = {"type": "message", "id": "msg_1", "role": "assistant", "content": [], "model": body["model"], "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 900, "output_tokens": 1}}
            events = [{"type": "message_start", "message": start}, {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}]
            events += [{"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": p}} for p in pieces]
            events += [{"type": "content_block_stop", "index": 0}, {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None}, "usage": {"output_tokens": 100}}, {"type": "message_stop"}]
            data = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)
        else:
            events = [{"choices": [{"delta": {"content": p}}]} for p in pieces]
            events += [{"choices": [{"delta": {}, "finish_reason": "stop"}]}, {"choices": [], "usage": {"prompt_tokens": 900, "completion_tokens": 100}}]
            data = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
        self._send(to, 200, data.encode(), "text/event-stream")
