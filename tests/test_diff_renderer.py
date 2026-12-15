import unittest

from open_voice.diff_renderer import (
    STATE_ERROR,
    STATE_READY,
    STATE_UNSUPPORTED,
    build_payload,
    payload_json,
    render_html,
)
from open_voice.grading_schema import GradingResult


class DiffRendererTests(unittest.TestCase):
    def test_ready_payload_and_html(self):
        result = GradingResult(
            transcript="Paris",
            matched=["Paris"],
            missed=["France"],
            incorrect=["London"],
            suggested_rating=3,
            coaching_note="Good recall.",
        )
        payload = build_payload(result, state=STATE_READY, card_id=7)
        self.assertEqual(payload["suggested_rating_label"], "Good")
        html = render_html(payload)
        self.assertIn("Matched", html)
        self.assertIn("Missed", html)
        self.assertIn("Incorrect", html)
        self.assertIn("Good recall.", html)
        self.assertIn("Paris", html)

    def test_model_output_is_escaped(self):
        result = GradingResult(
            transcript="<script>alert(1)</script>",
            matched=['<img src=x onerror="alert(2)">'],
            missed=["<b>bold</b>"],
            incorrect=["&amp;"],
            suggested_rating=2,
            coaching_note="<svg onload=alert(3)>",
        )
        payload = build_payload(result)
        html = render_html(payload)
        self.assertNotIn("<script>", html)
        self.assertNotIn("<img", html)
        self.assertNotIn("<svg", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertIn("&lt;img", html)

    def test_payload_clamps_lists_and_lengths(self):
        result = GradingResult(
            transcript="x" * 5000,
            matched=[f"item {i}" for i in range(30)],
            missed=["y" * 300],
            incorrect=[],
            suggested_rating=9,
            coaching_note="z" * 2000,
        )
        payload = build_payload(result)
        self.assertEqual(len(payload["matched"]), 12)
        self.assertLessEqual(len(payload["missed"][0]), 200)
        self.assertLessEqual(len(payload["transcript"]), 4000)
        self.assertLessEqual(len(payload["coaching_note"]), 1000)
        self.assertEqual(payload["suggested_rating"], 4)

    def test_error_payload_never_raw(self):
        payload = build_payload(
            state=STATE_ERROR,
            error="<script>bad</script>",
            retryable=True,
        )
        html = render_html(payload)
        self.assertNotIn("<script>", html)
        self.assertIn("Retry", html)
        self.assertIn("Dismiss", html)

    def test_unsupported_payload(self):
        payload = build_payload(
            state=STATE_UNSUPPORTED,
            unsupported_reason="This card appears to be image-only.",
        )
        html = render_html(payload)
        self.assertIn("image-only", html)

    def test_payload_json_is_js_safe(self):
        payload = build_payload(
            GradingResult(transcript="</script>\u2028"),
            state=STATE_READY,
        )
        raw = payload_json(payload)
        self.assertNotIn("</script>", raw)
        self.assertNotIn("\u2028", raw)


if __name__ == "__main__":
    unittest.main()
