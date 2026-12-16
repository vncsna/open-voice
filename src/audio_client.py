from __future__ import annotations

import base64
import json
import socket
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Mapping, Optional

from .addon_log import get_logger
from .config import api_key_from_config, redact_secret
from .grading_schema import (
    DEFAULT_FEEDBACK_LANGUAGE,
    DEFAULT_MAX_TOKENS,
    DEFAULT_MODEL,
    GradingParseError,
    GradingResult,
    _content_to_text,
    build_request_body,
    parse_result,
)

ADDON_TITLE = "Open Voice"
DEFAULT_TIMEOUT_SECONDS = 600
# 10 minutes of 16 kHz mono 16-bit PCM is 19.2 MB; allow some headroom.
MAX_AUDIO_BYTES = 20 * 1024 * 1024
logger = get_logger(__name__)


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
        timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
        max_retries: int = 1,
    ) -> None:
        self.api_key = (api_key or "").strip()
        self.base_url = (base_url or "").rstrip("/") or "https://openrouter.ai/api/v1"
        self.model = model or DEFAULT_MODEL
        self.timeout_seconds = max(5, int(timeout_seconds))
        self.max_retries = max(0, min(2, int(max_retries)))
        self.last_usage: Optional[Dict[str, Any]] = None
        self.last_finish_reason: Optional[str] = None
        self.last_has_reasoning = False

    @classmethod
    def from_config(cls, config: Mapping[str, Any]) -> "OpenRouterClient":
        key = api_key_from_config(config)
        return cls(
            key,
            base_url=str(config.get("api_base_url") or "https://openrouter.ai/api/v1"),
            model=str(config.get("model") or DEFAULT_MODEL),
            timeout_seconds=int(
                config.get("timeout_seconds") or DEFAULT_TIMEOUT_SECONDS
            ),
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
                logger.warning(
                    "OpenRouter request %s %s failed: HTTP %s: %s",
                    method,
                    path,
                    exc.code,
                    message,
                )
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
        if isinstance(first, dict):
            reason = first.get("finish_reason")
            self.last_finish_reason = reason if isinstance(reason, str) else None
        else:
            self.last_finish_reason = None
        message = first.get("message") if isinstance(first, dict) else None
        self.last_has_reasoning = bool(
            isinstance(message, dict)
            and (message.get("reasoning") or message.get("reasoning_details"))
        )
        return message.get("content") if isinstance(message, dict) else None

    def _completion_details(self, content: Any) -> str:
        text = _content_to_text(content)
        preview = " ".join(text.split())
        if not preview:
            preview = "(empty response)"
        elif len(preview) > 120:
            preview = preview[:119].rstrip() + "…"
        details = [f"response preview: {preview!r}"]
        if self.last_finish_reason:
            details.append(f"finish_reason={self.last_finish_reason}")
        reasoning_tokens = None
        if isinstance(self.last_usage, dict):
            completion_details = self.last_usage.get("completion_tokens_details")
            if isinstance(completion_details, dict):
                reasoning_tokens = completion_details.get("reasoning_tokens")
        if self.last_finish_reason == "length":
            if reasoning_tokens:
                details.append(
                    "the model exhausted max_tokens after spending "
                    f"{reasoning_tokens} tokens on reasoning"
                )
            else:
                details.append("the model hit the max_tokens limit")
        elif reasoning_tokens:
            details.append(f"reasoning_tokens={reasoning_tokens}")
        elif self.last_has_reasoning:
            details.append("the model emitted reasoning alongside the reply")
        return "; ".join(details)

    def _log_bad_response(
        self,
        label: str,
        exc: Exception,
        content: Any,
        body: Dict[str, Any],
    ) -> None:
        text = self._redact(_content_to_text(content))
        logger.warning(
            "%s failed: %s (model=%s, finish_reason=%s, response=%r)",
            label,
            exc,
            self.model,
            self.last_finish_reason,
            text[:1000],
        )
        usage = self.last_usage
        if usage:
            logger.debug("%s token usage: %s (max_tokens=%s)", label, usage, body.get("max_tokens"))

    def chat(
        self,
        messages: List[Dict[str, str]],
        *,
        max_tokens: int = DEFAULT_MAX_TOKENS,
        temperature: float = 0.3,
    ) -> str:
        """Send a text-only follow-up conversation to the configured model."""
        if not messages:
            raise BadRequestError("No chat messages were provided.")
        body = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        content = self._request_completion(body)
        text = _content_to_text(content).strip()
        if not text:
            details = self._completion_details(content)
            logger.warning("Follow-up chat reply was empty: %s", details)
            raise ResponseFormatError(
                f"The model returned an empty follow-up reply ({details})."
            )
        return text

    def grade(
        self,
        audio_wav: bytes,
        *,
        front: str,
        back: str,
        rubric_mode: str = "auto",
        feedback_language: str = DEFAULT_FEEDBACK_LANGUAGE,
        max_tokens: int = DEFAULT_MAX_TOKENS,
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
        except GradingParseError as exc:
            self._log_bad_response("Initial grading response", exc, content, body)

        # One repair attempt: ask for JSON again using the original request and
        # malformed reply as context. Keep the full token budget so reasoning
        # models can finish.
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
        repair_body["max_tokens"] = int(max_tokens)
        repair_content = self._request_completion(repair_body)
        try:
            return parse_result(repair_content)
        except GradingParseError as exc:
            self._log_bad_response(
                "Grading repair response", exc, repair_content, repair_body
            )
            details = self._completion_details(repair_content)
            raise ResponseFormatError(
                "The model did not return valid grading JSON after a repair "
                f"attempt: {exc}. {details}. Retry, or switch to another model "
                "in Open Voice's config; details were written to the add-on log."
            ) from None


def make_client(config: Mapping[str, Any]) -> OpenRouterClient:
    return OpenRouterClient.from_config(config)
