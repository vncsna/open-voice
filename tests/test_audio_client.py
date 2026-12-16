import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from src.audio_client import (
    AuthenticationError,
    InsufficientCreditsError,
    MissingAPIKeyError,
    OpenRouterClient,
    ResponseFormatError,
)


class _MockState:
    def __init__(self):
        self.requests = []
        self.responses = []


def _make_handler(state):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _respond(self, method):
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else b""
            state.requests.append(
                {
                    "method": method,
                    "path": self.path,
                    "headers": dict(self.headers),
                    "body": body,
                }
            )
            if state.responses:
                status, payload = state.responses.pop(0)
            else:
                status, payload = 500, {"error": {"message": "no response queued"}}
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            self._respond("GET")

        def do_POST(self):
            self._respond("POST")

    return Handler


class AudioClientTests(unittest.TestCase):
    def setUp(self):
        self.state = _MockState()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(self.state))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_port}/api/v1"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def _client(self, **kwargs):
        defaults = {
            "api_key": "sk-or-test-secret",
            "base_url": self.base_url,
            "model": "qwen/qwen3.8-omni-flash",
            "timeout_seconds": 5,
            "max_retries": 1,
        }
        defaults.update(kwargs)
        return OpenRouterClient(**defaults)

    def test_missing_key_makes_no_request(self):
        client = self._client(api_key="")
        with self.assertRaises(MissingAPIKeyError):
            client.grade(b"RIFF", front="f", back="b")
        self.assertEqual(self.state.requests, [])

    def test_grade_success(self):
        content = json.dumps(
            {
                "transcript": "Paris",
                "matched": ["Paris"],
                "missed": [],
                "incorrect": [],
                "suggested_rating": 4,
                "coaching_note": "Nice.",
            }
        )
        self.state.responses.append(
            (
                200,
                {
                    "choices": [{"message": {"content": content}}],
                    "usage": {"total_tokens": 100},
                },
            )
        )
        result = self._client().grade(
            b"RIFFfake", front="Capital?", back="Paris", feedback_language="en"
        )
        self.assertEqual(result.transcript, "Paris")
        self.assertEqual(result.suggested_rating, 4)
        request = self.state.requests[0]
        self.assertEqual(request["path"], "/api/v1/chat/completions")
        self.assertEqual(request["headers"]["Authorization"], "Bearer sk-or-test-secret")
        body = json.loads(request["body"])
        self.assertEqual(body["model"], "qwen/qwen3.8-omni-flash")
        self.assertEqual(body["messages"][1]["content"][1]["input_audio"]["format"], "wav")

    def test_auth_error_redacts_key(self):
        self.state.responses.append((401, {"error": {"message": "bad key sk-or-test-secret"}}))
        with self.assertRaises(AuthenticationError) as ctx:
            self._client().grade(b"RIFF", front="f", back="b")
        self.assertNotIn("sk-or-test-secret", str(ctx.exception))

    def test_insufficient_credits(self):
        self.state.responses.append((402, {"error": {"message": "no credits"}}))
        with self.assertRaises(InsufficientCreditsError):
            self._client().grade(b"RIFF", front="f", back="b")

    def test_retries_once_on_429(self):
        content = json.dumps({"transcript": "x", "suggested_rating": 3})
        self.state.responses.extend(
            [
                (429, {"error": {"message": "slow down"}}),
                (200, {"choices": [{"message": {"content": content}}]}),
            ]
        )
        result = self._client().grade(b"RIFF", front="f", back="b")
        self.assertEqual(result.transcript, "x")
        self.assertEqual(len(self.state.requests), 2)

    def test_invalid_response_json_retries_once_then_fails(self):
        self.state.responses.append((200, {"choices": [{"message": {"content": "nope"}}]}))
        self.state.responses.append((200, {"choices": [{"message": {"content": "still nope"}}]}))
        with self.assertLogs("src.audio_client", level="WARNING") as logs:
            with self.assertRaises(ResponseFormatError) as ctx:
                self._client().grade(b"RIFF", front="f", back="b")
        self.assertEqual(len(self.state.requests), 2)
        message = str(ctx.exception)
        self.assertIn("after a repair attempt", message)
        self.assertIn("No JSON object found in model response", message)
        self.assertIn("still nope", message)
        self.assertIn("add-on log", message)
        self.assertTrue(any("still nope" in line for line in logs.output))
        repair_body = json.loads(self.state.requests[1]["body"])
        self.assertEqual(repair_body["max_tokens"], 2048)

    def test_length_limited_response_explains_token_exhaustion(self):
        payload = {
            "choices": [
                {
                    "finish_reason": "length",
                    "message": {"content": "I think the answer is good."},
                }
            ],
            "usage": {
                "completion_tokens_details": {"reasoning_tokens": 650}
            },
        }
        self.state.responses.append((200, payload))
        self.state.responses.append((200, payload))
        with self.assertRaises(ResponseFormatError) as ctx:
            self._client().grade(b"RIFF", front="f", back="b")
        message = str(ctx.exception)
        self.assertIn("finish_reason=length", message)
        self.assertIn("exhausted max_tokens", message)
        self.assertIn("650 tokens on reasoning", message)

    def test_invalid_response_json_is_repaired(self):
        fixed = json.dumps({"transcript": "fixed", "suggested_rating": 4})
        self.state.responses.append((200, {"choices": [{"message": {"content": "nope"}}]}))
        self.state.responses.append((200, {"choices": [{"message": {"content": fixed}}]}))
        result = self._client().grade(b"RIFF", front="f", back="b")
        self.assertEqual(result.transcript, "fixed")
        self.assertEqual(result.suggested_rating, 4)
        self.assertEqual(len(self.state.requests), 2)
        repair_body = json.loads(self.state.requests[1]["body"])
        self.assertEqual(repair_body["messages"][-2]["role"], "assistant")

    def test_chat_sends_text_only_request(self):
        self.state.responses.append(
            (
                200,
                {"choices": [{"message": {"content": "  Because it is the capital.  "}}]},
            )
        )
        messages = [
            {"role": "system", "content": "Be a tutor."},
            {"role": "user", "content": "Why?"},
        ]
        answer = self._client().chat(messages, max_tokens=123)
        self.assertEqual(answer, "Because it is the capital.")
        request = self.state.requests[0]
        self.assertEqual(request["path"], "/api/v1/chat/completions")
        body = json.loads(request["body"])
        self.assertEqual(body["messages"], messages)
        self.assertEqual(body["max_tokens"], 123)
        self.assertNotIn("response_format", body)
        self.assertNotIn("input_audio", json.dumps(body))

    def test_chat_empty_reply_fails(self):
        self.state.responses.append((200, {"choices": [{"message": {"content": "   "}}]}))
        with self.assertRaises(ResponseFormatError):
            self._client().chat([{"role": "user", "content": "Why?"}])

    def test_test_key(self):
        self.state.responses.append((200, {"data": {"label": "my key"}}))
        data = self._client().test_key()
        self.assertEqual(data["label"], "my key")
        self.assertEqual(self.state.requests[0]["method"], "GET")
        self.assertEqual(self.state.requests[0]["path"], "/api/v1/key")


if __name__ == "__main__":
    unittest.main()
