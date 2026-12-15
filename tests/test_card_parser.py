import unittest

from open_voice.card_parser import (
    extract_cloze_answer,
    parse_card,
    sanitize_html,
)


class CardParserTests(unittest.TestCase):
    def test_sanitize_strips_markup_and_keeps_text(self):
        html = (
            "<div>What is <b>DNA</b>?</div>"
            "<script>alert('x')</script>"
            "<style>.x{}</style>"
        )
        self.assertEqual(sanitize_html(html), "What is DNA?")

    def test_sanitize_removes_sound_tags_and_preserves_tex(self):
        html = '<div>Listen [sound:foo.mp3] and compute $x^2 + y^2$.</div>'
        text = sanitize_html(html)
        self.assertEqual(text, "Listen and compute $x^2 + y^2$.")
        self.assertNotIn("sound:", text.lower())

    def test_entities_and_block_elements(self):
        html = "<p>Line &amp; one</p><p>Line&nbsp;two</p>"
        self.assertEqual(sanitize_html(html), "Line & one\nLine two")

    def test_cloze_active_answer_extracted(self):
        answer = (
            'Paris is the capital of <span class="cloze">France</span> '
            'and Rome is in <span class="cloze">Italy</span>.'
        )
        self.assertEqual(extract_cloze_answer(answer), "FranceItaly")
        parsed = parse_card(
            "<div>Paris is the capital of [...]</div>",
            answer,
            is_cloze=True,
        )
        self.assertTrue(parsed.is_cloze)
        self.assertEqual(parsed.back, "FranceItaly")

    def test_basic_card_parses(self):
        parsed = parse_card(
            "<div>Capital of France?</div>",
            "<div><b>Paris</b></div>",
        )
        self.assertTrue(parsed.is_usable)
        self.assertEqual(parsed.front, "Capital of France?")
        self.assertEqual(parsed.back, "Paris")
        self.assertFalse(parsed.is_cloze)

    def test_image_only_is_unsupported(self):
        parsed = parse_card(
            '<div><img src="x.png"></div>',
            '<div><img src="y.png"></div>',
        )
        self.assertFalse(parsed.is_usable)
        self.assertIn("image", parsed.unsupported_reason)

    def test_audio_only_is_unsupported(self):
        parsed = parse_card(
            "<div>[sound:question.mp3]</div>",
            "<div>[sound:answer.mp3]</div>",
        )
        self.assertFalse(parsed.is_usable)
        self.assertIn("audio", parsed.unsupported_reason)

    def test_empty_card_is_unsupported(self):
        parsed = parse_card("", "")
        self.assertFalse(parsed.is_usable)
        self.assertIsNotNone(parsed.unsupported_reason)

    def test_text_plus_image_is_usable_but_flagged(self):
        parsed = parse_card(
            '<div>Identify this <img src="x.png"> organ</div>',
            "<div>Heart</div>",
        )
        self.assertTrue(parsed.is_usable)
        self.assertTrue(parsed.has_images)
        self.assertEqual(parsed.front, "Identify this organ")

    def test_truncation(self):
        parsed = parse_card("a" * 50, "b" * 50, max_front_chars=10, max_back_chars=10)
        self.assertLessEqual(len(parsed.front), 10)
        self.assertLessEqual(len(parsed.back), 10)
        self.assertTrue(parsed.front.endswith("…"))


if __name__ == "__main__":
    unittest.main()
