#!/usr/bin/env python3
"""Tiny local OpenRouter mock for manual/integration testing.

Usage:
    python3 tools/mock_openrouter.py --port 8765

Then set in the add-on config:
    api_base_url: http://127.0.0.1:8765/api/v1
"""

from __future__ import annotations

import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SAMPLE_RESULT = {
    "transcript": "The capital of France is Paris.",
    "matched": ["Paris"],
    "missed": [],
    "incorrect": [],
    "suggested_rating": 4,
    "coaching_note": "Clear and correct answer.",
}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        print("mock_openrouter:", format % args)

    def _json(self, status: int, payload: dict) -> None:
        raw = json.dumps(payload, ensure_ascii=True).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path.endswith("/key"):
            self._json(200, {"data": {"label": "mock key", "limit": None}})
            return
        self._json(404, {"error": {"message": "not found"}})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        if not self.path.endswith("/chat/completions"):
            self._json(404, {"error": {"message": "not found"}})
            return
        try:
            request = json.loads(body.decode("utf-8"))
        except ValueError:
            self._json(400, {"error": {"message": "invalid json"}})
            return
        if not self.headers.get("Authorization", "").startswith("Bearer "):
            self._json(401, {"error": {"message": "missing key"}})
            return
        model = request.get("model", "unknown")
        print(
            "mock_openrouter: model=%s messages=%s"
            % (model, len(request.get("messages", [])))
        )
        self._json(
            200,
            {
                "id": "mock-completion",
                "model": model,
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": json.dumps(SAMPLE_RESULT),
                        },
                    }
                ],
                "usage": {"prompt_tokens": 100, "completion_tokens": 40},
            },
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"Mock OpenRouter listening on http://{args.host}:{args.port}/api/v1")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
