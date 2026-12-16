from __future__ import annotations

import os
from typing import Any, Dict, Mapping, Optional

DEFAULT_CONFIG: Dict[str, Any] = {
    "openrouter_api_key": "",
    "api_base_url": "https://openrouter.ai/api/v1",
    "model": "qwen/qwen3.8-omni-flash",
    "feedback_language": "en",
    "rubric_mode": "auto",
    "max_audio_seconds": 600,
    "timeout_seconds": 600,
    "auto_flip_on_submit": True,
    "auto_rate": False,
    "hotkey": "",
    "fallback_stt_api_key": "",
    "fallback_stt_base_url": "",
    "fallback_stt_model": "",
}

VALID_RUBRIC_MODES = ("auto", "strict_technical", "conceptual", "language_recall")

_MIN_AUDIO_SECONDS = 5
_MAX_AUDIO_SECONDS = 600
_MIN_TIMEOUT_SECONDS = 5
_MAX_TIMEOUT_SECONDS = 600


def _as_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"1", "true", "yes", "on"}:
            return True
        if lowered in {"0", "false", "no", "off"}:
            return False
    if isinstance(value, (int, float)):
        return bool(value)
    return default


def _as_int(value: Any, default: int, minimum: int, maximum: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, number))


def _as_text(value: Any, default: str = "") -> str:
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip()
    return str(value).strip()


def normalize_config(raw: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """Merge user config with defaults and clamp unsafe values."""
    source = dict(raw or {})
    config = dict(DEFAULT_CONFIG)

    for key in DEFAULT_CONFIG:
        if key in source and source[key] is not None:
            config[key] = source[key]

    config["openrouter_api_key"] = _as_text(config["openrouter_api_key"])
    config["api_base_url"] = (
        _as_text(config["api_base_url"], DEFAULT_CONFIG["api_base_url"]).rstrip("/")
        or DEFAULT_CONFIG["api_base_url"]
    )
    config["model"] = _as_text(config["model"], DEFAULT_CONFIG["model"]) or DEFAULT_CONFIG["model"]
    config["feedback_language"] = (
        _as_text(config["feedback_language"], DEFAULT_CONFIG["feedback_language"])
        or DEFAULT_CONFIG["feedback_language"]
    )

    rubric = _as_text(config["rubric_mode"], "auto").lower()
    config["rubric_mode"] = rubric if rubric in VALID_RUBRIC_MODES else "auto"

    config["max_audio_seconds"] = _as_int(
        config["max_audio_seconds"],
        DEFAULT_CONFIG["max_audio_seconds"],
        _MIN_AUDIO_SECONDS,
        _MAX_AUDIO_SECONDS,
    )
    config["timeout_seconds"] = _as_int(
        config["timeout_seconds"],
        DEFAULT_CONFIG["timeout_seconds"],
        _MIN_TIMEOUT_SECONDS,
        _MAX_TIMEOUT_SECONDS,
    )
    config["auto_flip_on_submit"] = _as_bool(
        config["auto_flip_on_submit"], DEFAULT_CONFIG["auto_flip_on_submit"]
    )
    config["auto_rate"] = _as_bool(config["auto_rate"], DEFAULT_CONFIG["auto_rate"])
    config["hotkey"] = _as_text(config["hotkey"])

    for key in ("fallback_stt_api_key", "fallback_stt_base_url", "fallback_stt_model"):
        config[key] = _as_text(config[key])

    return config


def api_key_from_config(
    config: Mapping[str, Any],
    environ: Optional[Mapping[str, str]] = None,
) -> str:
    """Return the configured key, preferring the env override when present."""
    env = os.environ if environ is None else environ
    override = (env.get("OPENROUTER_API_KEY") or "").strip()
    if override:
        return override
    return _as_text(config.get("openrouter_api_key"))


def redact_secret(value: str, secret: str) -> str:
    if not value or not secret:
        return value
    return value.replace(secret, "[redacted]")
