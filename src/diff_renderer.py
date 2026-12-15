from __future__ import annotations

import html
import json
from typing import Any, Dict, Iterable, List, Optional

from .grading_schema import GradingResult, rating_label

STATE_PENDING = "pending"
STATE_READY = "ready"
STATE_ERROR = "error"
STATE_UNSUPPORTED = "unsupported"
STATE_IDLE = "idle"

MAX_ITEMS = 12
MAX_ITEM_CHARS = 200
MAX_TRANSCRIPT_CHARS = 4000
MAX_COACHING_CHARS = 1000


def _clean_items(items: Optional[Iterable[str]]) -> List[str]:
    cleaned: List[str] = []
    for item in items or []:
        if not isinstance(item, str):
            continue
        text = item.strip()
        if not text:
            continue
        if len(text) > MAX_ITEM_CHARS:
            text = text[: MAX_ITEM_CHARS - 1].rstrip() + "…"
        cleaned.append(text)
        if len(cleaned) >= MAX_ITEMS:
            break
    return cleaned


def _clean_text(value: Optional[str], limit: int) -> str:
    if not isinstance(value, str):
        return ""
    text = value.strip()
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text


def build_payload(
    result: Optional[GradingResult] = None,
    *,
    state: str = STATE_READY,
    error: Optional[str] = None,
    error_kind: Optional[str] = None,
    retryable: bool = False,
    unsupported_reason: Optional[str] = None,
    card_id: Optional[int] = None,
    request_id: Optional[int] = None,
) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "state": state,
        "card_id": card_id,
        "request_id": request_id,
        "transcript": "",
        "matched": [],
        "missed": [],
        "incorrect": [],
        "suggested_rating": 3,
        "suggested_rating_label": rating_label(3),
        "coaching_note": "",
        "error": _clean_text(error, 600),
        "error_kind": error_kind or "",
        "retryable": bool(retryable),
        "unsupported_reason": _clean_text(unsupported_reason, 600),
    }
    if result is not None:
        rating = max(1, min(4, int(result.suggested_rating)))
        payload.update(
            {
                "transcript": _clean_text(result.transcript, MAX_TRANSCRIPT_CHARS),
                "matched": _clean_items(result.matched),
                "missed": _clean_items(result.missed),
                "incorrect": _clean_items(result.incorrect),
                "suggested_rating": rating,
                "suggested_rating_label": rating_label(rating),
                "coaching_note": _clean_text(result.coaching_note, MAX_COACHING_CHARS),
            }
        )
    return payload


def payload_json(payload: Dict[str, Any]) -> str:
    """JSON safe to embed in a JS eval string or HTML script context."""
    raw = json.dumps(payload, ensure_ascii=True, separators=(",", ":"))
    return (
        raw.replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )


def _section(title: str, items: List[str], css_class: str) -> str:
    if not items:
        return ""
    entries = "".join(
        f'<li class="{css_class}-item">{html.escape(item)}</li>' for item in items
    )
    return (
        f'<section class="ov-section ov-{css_class}">'
        f'<h4 class="ov-section-title">{html.escape(title)}</h4>'
        f'<ul class="ov-list">{entries}</ul>'
        "</section>"
    )


def render_html(payload: Dict[str, Any]) -> str:
    """Render a fallback panel. Model text is always escaped."""
    state = payload.get("state", STATE_READY)
    if state == STATE_UNSUPPORTED:
        reason = html.escape(payload.get("unsupported_reason") or "This card cannot be graded.")
        return (
            '<div class="ov-panel ov-state-unsupported" data-ov-panel="1">'
            '<div class="ov-header"><span class="ov-title">Open Voice</span></div>'
            f'<p class="ov-message">{reason}</p>'
            "</div>"
        )
    if state == STATE_ERROR:
        message = html.escape(payload.get("error") or "Grading failed.")
        retry = (
            '<button type="button" class="ov-button" data-ov-action="retry">Retry</button>'
            if payload.get("retryable")
            else ""
        )
        return (
            '<div class="ov-panel ov-state-error" data-ov-panel="1">'
            '<div class="ov-header"><span class="ov-title">Open Voice</span></div>'
            f'<p class="ov-message">{message}</p>'
            f'<div class="ov-actions">{retry}'
            '<button type="button" class="ov-button ov-secondary" '
            'data-ov-action="dismiss">Dismiss</button></div>'
            "</div>"
        )

    rating = int(payload.get("suggested_rating") or 3)
    label = html.escape(payload.get("suggested_rating_label") or rating_label(rating))
    coaching = html.escape(payload.get("coaching_note") or "")
    transcript = html.escape(payload.get("transcript") or "")

    sections = "".join(
        [
            _section("Matched", payload.get("matched") or [], "matched"),
            _section("Missed", payload.get("missed") or [], "missed"),
            _section("Incorrect", payload.get("incorrect") or [], "incorrect"),
        ]
    )
    coaching_html = (
        f'<p class="ov-coaching">{coaching}</p>' if coaching else ""
    )
    transcript_html = (
        '<details class="ov-transcript"><summary>Transcript</summary>'
        f"<p>{transcript}</p></details>"
        if transcript
        else ""
    )
    return (
        '<div class="ov-panel ov-state-ready" data-ov-panel="1">'
        '<div class="ov-header"><span class="ov-title">Open Voice</span>'
        f'<span class="ov-rating">Suggested: {label}</span></div>'
        f"{sections}{coaching_html}{transcript_html}"
        "</div>"
    )
