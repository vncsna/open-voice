from __future__ import annotations

import base64
import binascii
import json
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Mapping, Optional, Tuple

from .addon_log import get_logger
from .audio_client import (
    OpenRouterClient,
    OpenRouterError,
    make_client,
)
from .card_parser import parse_card
from .chat_schema import MAX_ANSWER_CHARS, MAX_QUESTION_CHARS, build_chat_messages
from .diff_renderer import (
    STATE_ERROR,
    STATE_PENDING,
    STATE_READY,
    STATE_UNSUPPORTED,
    build_payload,
    payload_json,
)

try:
    from aqt.operations import QueryOp
except Exception:  # pragma: no cover - only absent outside Anki
    QueryOp = None  # type: ignore[assignment]


MAX_CHUNKS = 512
# 10 minutes of 16 kHz mono 16-bit PCM is 19.2 MB; allow some headroom.
MAX_AUDIO_BYTES = 20 * 1024 * 1024
CHUNK_TIMEOUT_SECONDS = 90.0
logger = get_logger(__name__)


class ChunkError(ValueError):
    pass


@dataclass
class _ChunkSlot:
    total: int
    parts: Dict[int, str] = field(default_factory=dict)
    chars: int = 0
    updated_at: float = field(default_factory=time.monotonic)


class ChunkAssembler:
    """Reassemble base64 chunks sent over the JS bridge."""

    def __init__(
        self,
        *,
        max_bytes: int = MAX_AUDIO_BYTES,
        max_chunks: int = MAX_CHUNKS,
        timeout_seconds: float = CHUNK_TIMEOUT_SECONDS,
    ) -> None:
        self.max_bytes = max_bytes
        self.max_chunks = max_chunks
        self.timeout_seconds = timeout_seconds
        self._slots: Dict[str, _ChunkSlot] = {}

    def add(self, nonce: str, index: int, total: int, data: str) -> Optional[bytes]:
        if not isinstance(nonce, str) or not nonce or len(nonce) > 128:
            raise ChunkError("Invalid upload identifier.")
        if not isinstance(index, int) or not isinstance(total, int):
            raise ChunkError("Invalid chunk index.")
        if total < 1 or total > self.max_chunks:
            raise ChunkError("Invalid chunk count.")
        if index < 0 or index >= total:
            raise ChunkError("Chunk index out of range.")
        if not isinstance(data, str):
            raise ChunkError("Invalid chunk payload.")

        self.cleanup()
        slot = self._slots.get(nonce)
        if slot is None:
            slot = _ChunkSlot(total=total)
            self._slots[nonce] = slot
        elif slot.total != total:
            del self._slots[nonce]
            raise ChunkError("Chunk count changed mid-upload.")

        if index in slot.parts:
            raise ChunkError("Duplicate chunk received.")

        slot.chars += len(data)
        if slot.chars > ((self.max_bytes * 4) // 3) + 8:
            del self._slots[nonce]
            raise ChunkError("Recording is too large.")
        slot.parts[index] = data
        slot.updated_at = time.monotonic()

        if len(slot.parts) != slot.total:
            return None

        joined = "".join(slot.parts[i] for i in range(slot.total))
        del self._slots[nonce]
        try:
            payload = base64.b64decode(joined, validate=True)
        except (binascii.Error, ValueError):
            raise ChunkError("Upload was not valid base64.") from None
        if len(payload) > self.max_bytes:
            raise ChunkError("Recording is too large.")
        return payload

    def discard(self, nonce: Optional[str] = None) -> None:
        if nonce is None:
            self._slots.clear()
        else:
            self._slots.pop(nonce, None)

    def cleanup(self, now: Optional[float] = None) -> None:
        current = time.monotonic() if now is None else now
        stale = [
            nonce
            for nonce, slot in self._slots.items()
            if current - slot.updated_at > self.timeout_seconds
        ]
        for nonce in stale:
            del self._slots[nonce]


@dataclass
class PendingAudio:
    nonce: str
    wav: bytes
    card_id: int
    front: str
    back: str
    is_cloze: bool
    created_at: float = field(default_factory=time.monotonic)


def is_reviewer_context(context: Any) -> bool:
    if context is None:
        return False
    name = context.__class__.__name__
    return name == "Reviewer"


def card_is_cloze(card: Any) -> bool:
    """Return whether the card's note type is Cloze (1), across Anki versions."""
    try:
        if callable(getattr(card, "note_type", None)):
            note_type = card.note_type()
        else:
            note_type = card.model()
    except Exception:
        return False
    try:
        if isinstance(note_type, Mapping):
            return int(note_type.get("type", 0)) == 1
        return int(getattr(note_type, "type", 0)) == 1
    except (TypeError, ValueError):
        return False


class ReviewerController:
    """Owns the reviewer-side state machine and JS/Python protocol."""

    def __init__(
        self,
        mw: Any,
        config_getter: Callable[[], Mapping[str, Any]],
        *,
        client_factory: Callable[[Mapping[str, Any]], OpenRouterClient] = make_client,
        permissions: Any = None,
    ) -> None:
        self.mw = mw
        self._config_getter = config_getter
        self._client_factory = client_factory
        self.assembler = ChunkAssembler()
        self.permissions = permissions
        self._webview: Any = None
        self._card_id: Optional[int] = None
        self._recording_card_id: Optional[int] = None
        self._pending: Optional[PendingAudio] = None
        self._in_flight = False
        self._token = 0
        self._last_payload: Optional[Dict[str, Any]] = None
        self._chat_in_flight = False
        self._chat_token = 0
        self._chat_history: List[Dict[str, str]] = []
        self._chat_context: Optional[Dict[str, Any]] = None

    # -- hook handlers -------------------------------------------------

    def on_webview_will_set_content(self, web_content: Any, context: Any) -> None:
        if not is_reviewer_context(context):
            return
        web = getattr(context, "web", None)
        if web is not None:
            self._attach_webview(web)

    def on_js_message(
        self,
        handled: Tuple[bool, Any],
        message: str,
        context: Any,
    ) -> Tuple[bool, Any]:
        if handled[0] or not is_reviewer_context(context):
            return handled
        if not isinstance(message, str):
            return handled
        raw = message.strip()
        if not raw.startswith("{") and not raw.startswith("openvoice:"):
            return handled
        try:
            response = self._dispatch(raw, context)
        except Exception as exc:  # never let a bridge bug break review
            logger.exception("Open Voice could not process a reviewer message")
            response = {
                "ok": False,
                "error": (
                    "Open Voice could not process that message "
                    f"({exc.__class__.__name__}). Check the Open Voice add-on "
                    "log for details."
                ),
            }
        return (True, json.dumps(response, ensure_ascii=True))

    def on_reviewer_did_show_question(self, card: Any) -> None:
        self._reset_state()
        self._card_id = getattr(card, "id", None)
        self._recording_card_id = self._card_id
        self._attach_from_reviewer()
        self._configure_js()
        self._eval("window.OpenVoice && window.OpenVoice.reset();")

    def on_reviewer_did_show_answer(self, card: Any) -> None:
        self._attach_from_reviewer()
        # Manual flip while recording: stop capture and submit the clip.
        self._eval("window.OpenVoice && window.OpenVoice.stopAndSubmit();")
        if self._in_flight:
            self._eval("window.OpenVoice && window.OpenVoice.answerShown();")

    def on_reviewer_will_end(self) -> None:
        self._reset_state()
        self._eval("window.OpenVoice && window.OpenVoice.reset();")
        self._webview = None

    # -- message dispatch ----------------------------------------------

    def _dispatch(self, raw: str, context: Any) -> Dict[str, Any]:
        if raw.startswith("openvoice:"):
            command = raw.split(":", 1)[1]
            if command.startswith("rate:"):
                return self._handle_rate(command.split(":", 1)[1])
            return self._handle_command(command)

        try:
            message = json.loads(raw)
        except ValueError:
            return {"ok": False, "error": "Invalid JSON message."}
        if not isinstance(message, dict):
            return {"ok": False, "error": "Invalid message shape."}

        kind = message.get("openvoice")
        if kind == "audio-chunk":
            return self._handle_chunk(message)
        if kind == "chat":
            return self._handle_chat(message.get("question"))
        if kind == "rate":
            return self._handle_rate(message.get("ease"))
        if isinstance(kind, str):
            return self._handle_command(kind, context)
        return {"ok": False, "error": "Unknown Open Voice message."}

    def _handle_command(self, command: str, context: Any = None) -> Dict[str, Any]:
        if command == "mic-request":
            reviewer = getattr(self.mw, "reviewer", None)
            card = getattr(reviewer, "card", None) if reviewer is not None else None
            if card is not None:
                self._recording_card_id = int(getattr(card, "id", 0) or 0)
            if self.permissions is not None:
                self.permissions.allow_next_request()
            return {"ok": True}
        if command == "stop":
            self._eval("window.OpenVoice && window.OpenVoice.stopAndSubmit();")
            return {"ok": True}
        if command == "cancel":
            self._reset_state()
            return {"ok": True}
        if command == "dismiss":
            self._reset_state()
            self._eval("window.OpenVoice && window.OpenVoice.dismiss();")
            return {"ok": True}
        if command == "retry":
            return self._retry()
        if command == "status":
            return {
                "ok": True,
                "in_flight": self._in_flight,
                "has_pending": self._pending is not None,
                "card_id": self._card_id,
            }
        return {"ok": False, "error": "Unknown Open Voice command."}

    def _handle_chunk(self, message: Dict[str, Any]) -> Dict[str, Any]:
        nonce = message.get("nonce")
        index = message.get("index")
        total = message.get("total")
        data = message.get("data")
        try:
            wav = self.assembler.add(nonce, index, total, data)
        except ChunkError as exc:
            return {"ok": False, "error": str(exc)}
        if wav is None:
            return {"ok": True, "received": True}
        return self._accept_audio(str(nonce), wav)

    def _handle_rate(self, ease: Any) -> Dict[str, Any]:
        try:
            rating = int(ease)
        except (TypeError, ValueError):
            return {"ok": False, "error": "Invalid rating."}
        if rating not in (1, 2, 3, 4):
            return {"ok": False, "error": "Invalid rating."}
        if not self._answer_card(rating):
            return {"ok": False, "error": "The card is not on the answer side."}
        return {"ok": True, "rating": rating}

    # -- grading pipeline ----------------------------------------------

    def _accept_audio(self, nonce: str, wav: bytes) -> Dict[str, Any]:
        reviewer = getattr(self.mw, "reviewer", None)
        if reviewer is None:
            return {"ok": False, "error": "No reviewer is open."}
        reviewer_state = getattr(reviewer, "state", None)
        if reviewer_state not in ("question", "answer"):
            return {"ok": False, "error": "Recording arrived after the card changed."}
        card = getattr(reviewer, "card", None)
        if card is None:
            return {"ok": False, "error": "No current card."}

        card_id = int(getattr(card, "id", 0) or 0)
        if (
            self._recording_card_id is not None
            and card_id != int(self._recording_card_id)
        ):
            return {"ok": False, "error": "Recording arrived after the card changed."}
        try:
            question_html = card.question()
            answer_html = card.answer()
        except Exception:
            return {"ok": False, "error": "Could not read the current card."}
        is_cloze = card_is_cloze(card)

        parsed = parse_card(question_html, answer_html, is_cloze=is_cloze)
        if not parsed.is_usable:
            payload = build_payload(
                state=STATE_UNSUPPORTED,
                unsupported_reason=parsed.unsupported_reason,
                card_id=card_id,
            )
            self._show_payload(payload)
            return {"ok": True, "state": STATE_UNSUPPORTED}

        pending = PendingAudio(
            nonce=nonce,
            wav=wav,
            card_id=card_id,
            front=parsed.front,
            back=parsed.back,
            is_cloze=parsed.is_cloze,
        )
        self._pending = pending
        self._start_grading(pending)
        if bool(self._config_getter().get("auto_flip_on_submit", True)):
            self._show_answer()
        return {"ok": True, "state": STATE_PENDING}

    def _start_grading(self, pending: PendingAudio) -> None:
        if QueryOp is None:
            self._on_failure(
                self._token,
                pending.card_id,
                RuntimeError("Anki's background operation API is unavailable."),
            )
            return

        self._in_flight = True
        self._token += 1
        token = self._token
        config = dict(self._config_getter())
        client = self._client_factory(config)
        payload = build_payload(
            state=STATE_PENDING,
            card_id=pending.card_id,
            request_id=token,
        )
        self._show_payload(payload)

        logger.info(
            "Starting grading for card %s (model=%s, rubric=%s, language=%s)",
            pending.card_id,
            config.get("model"),
            config.get("rubric_mode"),
            config.get("feedback_language"),
        )

        def op(_col: Any) -> Any:
            return client.grade(
                pending.wav,
                front=pending.front,
                back=pending.back,
                rubric_mode=str(config.get("rubric_mode") or "auto"),
                feedback_language=str(config.get("feedback_language") or "en"),
            )

        def success(result: Any) -> None:
            self._on_success(token, pending.card_id, result, pending.front, pending.back)

        def failure(exc: Exception) -> None:
            self._on_failure(token, pending.card_id, exc)

        QueryOp(parent=self.mw, op=op, success=success).without_collection().failure(
            failure
        ).run_in_background()

    def _on_success(
        self,
        token: int,
        card_id: int,
        result: Any,
        front: str = "",
        back: str = "",
    ) -> None:
        if token != self._token or not self._card_is_current(card_id):
            return
        self._in_flight = False
        payload = build_payload(
            result,
            state=STATE_READY,
            card_id=card_id,
            request_id=token,
        )
        self._last_payload = payload
        self._chat_token += 1
        self._chat_in_flight = False
        self._chat_history = []
        self._chat_context = {
            "card_id": card_id,
            "front": front,
            "back": back,
        }
        self._show_payload(payload)
        self._pending = None
        logger.info(
            "Grading succeeded for card %s (suggested_rating=%s)",
            card_id,
            payload.get("suggested_rating"),
        )

        if bool(self._config_getter().get("auto_rate", False)):
            rating = int(payload.get("suggested_rating") or 0)
            if rating in (1, 2, 3, 4):
                self._answer_card(rating)

    def _on_failure(self, token: int, card_id: int, exc: Exception) -> None:
        if token != self._token or not self._card_is_current(card_id):
            return
        self._in_flight = False
        if isinstance(exc, OpenRouterError):
            message = str(exc)
            kind = exc.kind
            retryable = exc.retryable
            logger.warning(
                "Grading failed for card %s (kind=%s, retryable=%s): %s",
                card_id,
                kind,
                retryable,
                message,
            )
        else:
            logger.error(
                "Grading failed unexpectedly for card %s",
                card_id,
                exc_info=(type(exc), exc, exc.__traceback__),
            )
            message = (
                "Grading failed unexpectedly "
                f"({exc.__class__.__name__}). Check the Open Voice add-on "
                "log for details, then retry."
            )
            kind = "unexpected"
            retryable = True
        payload = build_payload(
            state=STATE_ERROR,
            error=message,
            error_kind=kind,
            retryable=retryable,
            card_id=card_id,
            request_id=token,
        )
        self._last_payload = payload
        self._show_payload(payload)

    # -- follow-up chat ------------------------------------------------

    def _handle_chat(self, question: Any) -> Dict[str, Any]:
        if not isinstance(question, str) or not question.strip():
            return {"ok": False, "error": "Write a follow-up question first."}
        text = question.strip()
        if len(text) > MAX_QUESTION_CHARS:
            return {
                "ok": False,
                "error": f"Question is too long (max {MAX_QUESTION_CHARS} characters).",
            }
        context = self._chat_context
        if (
            context is None
            or self._last_payload is None
            or self._last_payload.get("state") != STATE_READY
        ):
            return {"ok": False, "error": "Ask a follow-up after a graded answer."}
        card_id = int(context.get("card_id") or 0)
        if not self._card_is_current(card_id):
            return {"ok": False, "error": "The card changed. Record the answer again."}
        if self._chat_in_flight:
            return {"ok": False, "error": "A follow-up question is already running."}
        if QueryOp is None:
            return {
                "ok": False,
                "error": "Anki's background operation API is unavailable.",
            }

        config = dict(self._config_getter())
        client = self._client_factory(config)
        messages = build_chat_messages(
            front=str(context.get("front") or ""),
            back=str(context.get("back") or ""),
            grading=dict(self._last_payload),
            question=text,
            history=self._chat_history,
            feedback_language=str(config.get("feedback_language") or "en"),
        )

        self._chat_in_flight = True
        self._chat_token += 1
        token = self._chat_token
        self._show_chat_update(
            {"state": "pending", "question": text, "card_id": card_id}
        )

        def op(_col: Any) -> Any:
            return client.chat(messages)

        def success(result: Any) -> None:
            self._on_chat_success(token, card_id, text, result)

        def failure(exc: Exception) -> None:
            self._on_chat_failure(token, card_id, text, exc)

        QueryOp(parent=self.mw, op=op, success=success).without_collection().failure(
            failure
        ).run_in_background()
        return {"ok": True, "state": "pending", "card_id": card_id}

    def _on_chat_success(
        self,
        token: int,
        card_id: int,
        question: str,
        result: Any,
    ) -> None:
        if token != self._chat_token or not self._card_is_current(card_id):
            return
        self._chat_in_flight = False
        answer = result.strip() if isinstance(result, str) else ""
        if not answer:
            answer = "The model returned an empty reply. Try asking again."
        if len(answer) > MAX_ANSWER_CHARS:
            answer = answer[: MAX_ANSWER_CHARS - 1].rstrip() + "…"
        self._chat_history.extend(
            [
                {"role": "user", "content": question},
                {"role": "assistant", "content": answer},
            ]
        )
        if len(self._chat_history) > 20:
            self._chat_history = self._chat_history[-20:]
        self._show_chat_update(
            {
                "state": "ready",
                "question": question,
                "answer": answer,
                "card_id": card_id,
            }
        )

    def _on_chat_failure(
        self,
        token: int,
        card_id: int,
        question: str,
        exc: Exception,
    ) -> None:
        if token != self._chat_token or not self._card_is_current(card_id):
            return
        self._chat_in_flight = False
        if isinstance(exc, OpenRouterError):
            message = str(exc)
            logger.warning(
                "Follow-up failed for card %s (kind=%s): %s",
                card_id,
                exc.kind,
                message,
            )
        else:
            logger.error(
                "Follow-up failed unexpectedly for card %s",
                card_id,
                exc_info=(type(exc), exc, exc.__traceback__),
            )
            message = (
                "Follow-up failed unexpectedly "
                f"({exc.__class__.__name__}). Check the Open Voice add-on "
                "log for details, then try again."
            )
        self._show_chat_update(
            {
                "state": "error",
                "question": question,
                "error": message,
                "card_id": card_id,
            }
        )

    def _retry(self) -> Dict[str, Any]:
        if self._in_flight:
            return {"ok": False, "error": "A grading request is already running."}
        if self._pending is None:
            return {"ok": False, "error": "There is no recording to retry."}
        if not self._card_is_current(self._pending.card_id):
            return {"ok": False, "error": "The card changed. Record the answer again."}
        self._start_grading(self._pending)
        return {"ok": True, "state": STATE_PENDING}

    # -- UI / Anki helpers ---------------------------------------------

    def _show_payload(self, payload: Dict[str, Any]) -> None:
        js = f"window.OpenVoice && window.OpenVoice.showPayload({payload_json(payload)});"
        self._eval(js)

    def _show_chat_update(self, payload: Dict[str, Any]) -> None:
        js = f"window.OpenVoice && window.OpenVoice.chatUpdate({payload_json(payload)});"
        self._eval(js)

    def _configure_js(self) -> None:
        config = self._config_getter()
        settings = {
            "maxAudioSeconds": int(config.get("max_audio_seconds") or 600),
            "hotkey": str(config.get("hotkey") or ""),
            "autoFlipOnSubmit": bool(config.get("auto_flip_on_submit", True)),
            "cardId": self._card_id,
        }
        self._eval(
            "window.OpenVoice && window.OpenVoice.configure("
            + json.dumps(settings, ensure_ascii=True)
            + ");"
        )

    def _show_answer(self) -> bool:
        reviewer = getattr(self.mw, "reviewer", None)
        if reviewer is None or getattr(reviewer, "state", None) != "question":
            return False
        show = getattr(reviewer, "_showAnswer", None) or getattr(
            reviewer, "showAnswer", None
        )
        if show is None:
            return False
        try:
            show()
            return True
        except Exception:
            return False

    def _answer_card(self, ease: int) -> bool:
        reviewer = getattr(self.mw, "reviewer", None)
        if reviewer is None or getattr(reviewer, "state", None) != "answer":
            return False
        answer = getattr(reviewer, "_answerCard", None) or getattr(
            reviewer, "answerCard", None
        )
        if answer is None:
            return False
        try:
            answer(ease)
            return True
        except Exception:
            return False

    def _card_is_current(self, card_id: int) -> bool:
        reviewer = getattr(self.mw, "reviewer", None)
        if reviewer is None:
            return False
        card = getattr(reviewer, "card", None)
        return card is not None and int(getattr(card, "id", 0) or 0) == int(card_id)

    def _attach_from_reviewer(self) -> None:
        reviewer = getattr(self.mw, "reviewer", None)
        web = getattr(reviewer, "web", None) if reviewer is not None else None
        if web is not None:
            self._attach_webview(web)

    def _attach_webview(self, web: Any) -> None:
        self._webview = web
        if self.permissions is None:
            return
        page_getter = getattr(web, "page", None)
        if page_getter is None:
            return
        try:
            page = page_getter()
        except Exception:
            return
        self.permissions.attach(page)

    def _eval(self, js: str) -> None:
        web = self._webview
        if web is None:
            self._attach_from_reviewer()
            web = self._webview
        if web is None:
            return
        try:
            web.eval(js)
        except Exception:
            pass

    def _reset_state(self) -> None:
        self._token += 1
        self._in_flight = False
        self._pending = None
        self._last_payload = None
        self._chat_token += 1
        self._chat_in_flight = False
        self._chat_history = []
        self._chat_context = None
        self.assembler.discard()
