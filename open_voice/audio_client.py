from __future__ import annotations

import base64
import json
import socket
import time
import urllib.error
import urllib.request
from typing import Any, Dict, Mapping, Optional

from .config import api_key_from_config, redact_secret
from .grading_schema import (
    DEFAULT_FEEDBACK_LANGUAGE,
    DEFAULT_MODEL,
    GradingParseError,
    GradingResult,
    _content_to_text,
    build_request_body,
    parse_result,
)

ADDON_TITLE = "Open Voice"
MAX_AUDIO_BYTES = 8 * 1024 * 1024


class OpenRouterError(Exception):
    """User-safe OpenRouter failure. Never contains the API key."""

    kind = "error"
    retryable = False

    def __init__(
        self,
        message: str,
        *,
        kind: Optional[str] = None,
        retryable: Optional[bool] = None,
        status: Optional[int] = None,
    ) -> None:
        super().__init__(message)
        if kind is not None:
            self.kind = kind
        if retryable is not None:
            self.retryable = retryable
        self.status = status


class MissingAPIKeyError(OpenRouterError):
    kind = "missing_key"


class AuthenticationError(OpenRouterError):
    kind = "auth"


class InsufficientCreditsError(OpenRouterError):
    kind = "credits"


class RateLimitError(OpenRouterError):
    kind = "rate_limit"
    retryable = True


class ModelUnavailableError(OpenRouterError):
    kind = "model"


class BadRequestError(OpenRouterError):
    kind = "bad_request"


class ServerError(OpenRouterError):
    kind = "server"
    retryable = True


class NetworkError(OpenRouterError):
    kind = "network"
    retryable = True


class RequestTimeoutError(OpenRouterError):
    kind = "timeout"
    retryable = True


class ResponseFormatError(OpenRouterError):
    kind = "response_format"


class AudioTooLargeError(BadRequestError):
    kind = "audio_too_large"


def _error_message_from_body(body: bytes) -> str:
    try:
        payload = json.loads(body.decode("utf-8", "replace"))
    except (ValueError, UnicodeDecodeError):
        text = body.decode("utf-8", "replace").strip()
        return text[:300] or "Unknown error"
    if isinstance(payload, dict):
        error = payload.get("error")
        if isinstance(error, dict):
            message = error.get("message")
            if isinstance(message, str) and message.strip():
                return message.strip()[:300]
        if isinstance(error, str) and error.strip():
            return error.strip()[:300]
        message = payload.get("message")
        if isinstance(message, str) and message.strip():
            return message.strip()[:300]
    return "Unknown error"


def _error_for_status(status: int, message: str) -> OpenRouterError:
    if status == 401:
        return AuthenticationError(
            "OpenRouter rejected the API key. Check the key in the add-on config.",
            status=status,
        )
    if status == 402:
        return InsufficientCreditsError(
            "OpenRouter reports insufficient credits. Add credits or switch accounts.",
            status=status,
        )
    if status == 404:
        return ModelUnavailableError(
            f"The selected model is unavailable: {message}",
            status=status,
        )
    if status == 429:
        return RateLimitError(
            "OpenRouter rate-limited the request. Wait a moment and retry.",
            status=status,
        )
    if status >= 500:
        return ServerError(
            f"OpenRouter had a server error ({status}). Retry shortly.",
            status=status,
        )
    if status == 400:
        return BadRequestError(
            f"OpenRouter rejected the request: {message}",
            status=status,
        )
    return OpenRouterError(
        f"OpenRouter request failed ({status}): {message}",
        status=status,
    )


class OpenRouterClient:
    """Small synchronous OpenRouter client meant to run inside QueryOp."""

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = "https://openrouter.ai/api/v1",
        model: str = DEFAULT_MODEL,
        timeout_seconds: int = 30,
        max_retries: int = 1,
    ) -> None:
        self.api_key = (api_key or "").strip()
        self.base_url = (base_url or "").rstrip("/") or "https://openrouter.ai/api/v1"
        self.model = model or DEFAULT_MODEL
        self.timeout_seconds = max(5, int(timeout_seconds))
        self.max_retries = max(0, min(2, int(max_retries)))
        self.last_usage: Optional[Dict[str, Any]] = None

    @classmethod
    def from_config(cls, config: Mapping[str, Any]) -> "OpenRouterClient":
        key = api_key_from_config(config)
        return cls(
            key,
            base_url=str(config.get("api_base_url") or "https://openrouter.ai/api/v1"),
            model=str(config.get("model") or DEFAULT_MODEL),
            timeout_seconds=int(config.get("timeout_seconds") or 30),
        )

    def _headers(self) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "X-Title": ADDON_TITLE,
        }

    def _redact(self, message: str) -> str:
        return redact_secret(message, self.api_key)

    def _request(
        self,
        path: str,
        *,
        method: str = "GET",
        body: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        if not self.api_key:
            raise MissingAPIKeyError(
                "No OpenRouter API key is configured. Open Tools → Add-ons → "
                "Open Voice → Config and paste a key."
            )

        url = f"{self.base_url}{path}"
        data = None
        if body is not None:
            data = json.dumps(body, ensure_ascii=True).encode("utf-8")

        attempt = 0
        while True:
            request = urllib.request.Request(
                url,
                data=data,
                method=method,
                headers=self._headers(),
            )
            try:
                with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
                    raw = response.read()
            except urllib.error.HTTPError as exc:
                try:
                    raw_body = exc.read()
                finally:
                    exc.close()
                message = self._redact(_error_message_from_body(raw_body))
                error = _error_for_status(exc.code, message)
                if error.retryable and attempt < self.max_retries:
                    attempt += 1
                    time.sleep(0.75)
                    continue
                raise error from None
            except urllib.error.URLError as exc:
                reason = getattr(exc, "reason", exc)
                if isinstance(reason, socket.timeout):
                    if attempt < self.max_retries:
                        attempt += 1
                        continue
                    raise RequestTimeoutError(
                        "The OpenRouter request timed out. Check the connection and retry."
                    ) from None
                if attempt < self.max_retries:
                    attempt += 1
                    time.sleep(0.5)
                    continue
                raise NetworkError(
                    "Could not reach OpenRouter. Check the connection and retry."
                ) from None
            except socket.timeout:
                if attempt < self.max_retries:
                    attempt += 1
                    continue
                raise RequestTimeoutError(
                    "The OpenRouter request timed out. Check the connection and retry."
                ) from None

            try:
                payload = json.loads(raw.decode("utf-8", "replace"))
            except (ValueError, UnicodeDecodeError):
                raise ResponseFormatError(
                    "OpenRouter returned a response that was not valid JSON."
                ) from None
            if not isinstance(payload, dict):
                raise ResponseFormatError("OpenRouter returned an unexpected response shape.")
            return payload

    def test_key(self) -> Dict[str, Any]:
        """Validate the key without spending audio tokens."""
        payload = self._request("/key")
        data = payload.get("data")
        return data if isinstance(data, dict) else payload

    def _request_completion(self, body: Dict[str, Any]) -> Any:
        payload = self._request("/chat/completions", method="POST", body=body)
        usage = payload.get("usage")
        self.last_usage = usage if isinstance(usage, dict) else None

        choices = payload.get("choices")
        if not isinstance(choices, list) or not choices:
            raise ResponseFormatError("The model returned no choices.")
        first = choices[0]
        message = first.get("message") if isinstance(first, dict) else None
        return message.get("content") if isinstance(message, dict) else None

    def grade(
        self,
        audio_wav: bytes,
        *,
        front: str,
        back: str,
        rubric_mode: str = "auto",
        feedback_language: str = DEFAULT_FEEDBACK_LANGUAGE,
        max_tokens: int = 700,
    ) -> GradingResult:
        if not audio_wav:
            raise BadRequestError("No audio was captured. Record the answer again.")
        if len(audio_wav) > MAX_AUDIO_BYTES:
            raise AudioTooLargeError(
                "The recording is too large. Lower the maximum recording length."
            )

        audio_base64 = base64.b64encode(audio_wav).decode("ascii")
        body = build_request_body(
            model=self.model,
            audio_base64=audio_base64,
            front=front,
            back=back,
            rubric_mode=rubric_mode,
            feedback_language=feedback_language,
            max_tokens=max_tokens,
        )
        content = self._request_completion(body)
        try:
            return parse_result(content)
        except GradingParseError:
            pass

        # One repair attempt: ask for JSON again using the malformed reply as
        # context. No audio is resent, so this stays cheap.
        repair_body = dict(body)
        repair_body["messages"] = list(body["messages"]) + [
            {"role": "assistant", "content": _content_to_text(content)},
            {
                "role": "user",
                "content": (
                    "Your previous response was not valid grading JSON. Return ONLY "
                    "the JSON object with the required fields, with no markdown or prose."
                ),
            },
        ]
        repair_body["max_tokens"] = min(int(max_tokens), 600)
        repair_content = self._request_completion(repair_body)
        try:
            return parse_result(repair_content)
        except GradingParseError as exc:
            raise ResponseFormatError(
                f"The model did not return valid grading JSON: {exc}"
            ) from None


def make_client(config: Mapping[str, Any]) -> OpenRouterClient:
    return OpenRouterClient.from_config(config)
