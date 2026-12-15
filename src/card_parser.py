from __future__ import annotations

import re
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import List, Optional

_SOUND_RE = re.compile(r"\[sound:[^\]]+\]", re.IGNORECASE)
_WHITESPACE_RE = re.compile(r"[ \t\r\f\v]+")
_BLOCK_TAGS = {
    "address",
    "article",
    "aside",
    "blockquote",
    "br",
    "dd",
    "div",
    "dl",
    "dt",
    "fieldset",
    "figcaption",
    "figure",
    "footer",
    "form",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "header",
    "hr",
    "li",
    "main",
    "nav",
    "ol",
    "p",
    "pre",
    "section",
    "table",
    "tbody",
    "td",
    "tfoot",
    "th",
    "thead",
    "tr",
    "ul",
}
_SKIP_TAGS = {
    "head",
    "noscript",
    "script",
    "style",
    "template",
    "title",
}


@dataclass(frozen=True)
class CardContent:
    front: str
    back: str
    is_cloze: bool = False
    has_images: bool = False
    has_audio: bool = False
    unsupported_reason: Optional[str] = None

    @property
    def is_usable(self) -> bool:
        return self.unsupported_reason is None


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: List[str] = []
        self.cloze_parts: List[str] = []
        self.has_images = False
        self.has_audio = False
        self._skip_depth = 0
        self._cloze_depth = 0

    def handle_starttag(self, tag: str, attrs) -> None:
        tag = tag.lower()
        if tag in _SKIP_TAGS:
            self._skip_depth += 1
            return
        if tag == "img":
            self.has_images = True
        if tag in {"audio", "source"}:
            self.has_audio = True
        if tag in _BLOCK_TAGS:
            self._newline()
        if tag == "span":
            classes = dict(attrs).get("class", "")
            if "cloze" in classes.split():
                self._cloze_depth += 1

    def handle_startendtag(self, tag: str, attrs) -> None:
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in _SKIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if tag == "span" and self._cloze_depth:
            self._cloze_depth -= 1
        if tag in _BLOCK_TAGS:
            self._newline()

    def handle_data(self, data: str) -> None:
        if self._skip_depth:
            return
        if "[sound:" in data.lower():
            self.has_audio = True
        cleaned = _SOUND_RE.sub(" ", data)
        if not cleaned.strip():
            if cleaned:
                self.parts.append(cleaned)
            return
        self.parts.append(cleaned)
        if self._cloze_depth:
            self.cloze_parts.append(cleaned)

    def _newline(self) -> None:
        if self.parts and not self.parts[-1].endswith("\n"):
            self.parts.append("\n")

    def text(self) -> str:
        return _normalize("".join(self.parts))

    def cloze_text(self) -> str:
        return _normalize("".join(self.cloze_parts))


def _normalize(value: str) -> str:
    value = value.replace("\xa0", " ")
    lines = [_WHITESPACE_RE.sub(" ", line).strip() for line in value.splitlines()]
    return "\n".join(line for line in lines if line).strip()


def _extract(html: str) -> _TextExtractor:
    parser = _TextExtractor()
    try:
        parser.feed(html or "")
        parser.close()
    except Exception:
        # Malformed card HTML should not make review unusable. Fall back to
        # a conservative regex-based tag strip.
        fallback = re.sub(r"<[^>]+>", " ", html or "")
        fallback = _SOUND_RE.sub(" ", fallback)
        parser.parts = [fallback]
    return parser


def sanitize_html(html: str) -> str:
    """Return readable card text while preserving raw TeX and line breaks."""
    return _extract(html).text()


def extract_cloze_answer(html: str) -> str:
    """Extract text rendered inside Anki's active-cloze span(s), if present."""
    return _extract(html).cloze_text()


def _truncate(value: str, max_chars: int) -> str:
    if max_chars <= 0 or len(value) <= max_chars:
        return value
    return value[: max_chars - 1].rstrip() + "…"


def parse_card(
    question_html: str,
    answer_html: str,
    *,
    is_cloze: bool = False,
    max_front_chars: int = 3000,
    max_back_chars: int = 3000,
) -> CardContent:
    """Build the text reference sent to the grading model.

    For cloze cards, the active cloze answer is preferred over the entire
    rendered back side. That avoids asking the model to grade against other
    cloze deletions that were not part of this card.
    """
    question = _extract(question_html)
    answer = _extract(answer_html)

    front = _truncate(question.text(), max_front_chars)
    back_full = _truncate(answer.text(), max_back_chars)
    cloze_answer = extract_cloze_answer(answer_html)
    back = _truncate(cloze_answer or back_full, max_back_chars)

    has_images = question.has_images or answer.has_images
    has_audio = question.has_audio or answer.has_audio

    reason: Optional[str] = None
    if not front and not back:
        if has_audio and not has_images:
            reason = "This card appears to be audio-only."
        elif has_images and not has_audio:
            reason = "This card appears to be image-only."
        else:
            reason = "This card has no text to grade."
    elif not front:
        reason = "This card's question has no text to compare against."
    elif not back:
        reason = "This card has no reference answer text."

    return CardContent(
        front=front,
        back=back,
        is_cloze=is_cloze,
        has_images=has_images,
        has_audio=has_audio,
        unsupported_reason=reason,
    )
