import unittest

from src.grading_schema import (
    DEFAULT_FEEDBACK_LANGUAGE,
    DEFAULT_MODEL,
    GradingParseError,
    build_request_body,
    build_system_prompt,
    build_user_text,
    parse_result,
    rating_label,
)


class GradingSchemaTests(unittest.TestCase):
    def test_default_model_and_language(self):
        self.assertEqual(DEFAULT_MODEL, "qwen/qwen3.8-omni-flash")
        self.assertEqual(DEFAULT_FEEDBACK_LANGUAGE, "en")

    def test_system_prompt_includes_rubric_and_language(self):
        prompt = build_system_prompt(rubric_mode="strict_technical", feedback_language="en")
        self.assertIn("strict technical rubric", prompt)
        self.assertIn("English", build_system_prompt(feedback_language="English"))
        self.assertIn("in English", prompt)
        self.assertIn("intermediate calculations", prompt)
        self.assertIn("unless the number itself is the card's core point", prompt)

    def test_user_text_wraps_card_fields(self):
        text = build_user_text("Front <script>", "Back", rubric_mode="conceptual")
        self.assertIn("<card_front>", text)
        self.assertIn("<reference_answer>", text)
        self.assertIn("conceptual", text)

    def test_request_body_contains_audio_block(self):
        body = build_request_body(
            model="",
            audio_base64="AAAA",
            front="front",
            back="back",
        )
        self.assertEqual(body["model"], DEFAULT_MODEL)
        self.assertEqual(body["max_tokens"], 2048)
        self.assertEqual(body["response_format"], {"type": "json_object"})
        user_content = body["messages"][1]["content"]
        audio = [part for part in user_content if part["type"] == "input_audio"][0]
        self.assertEqual(audio["input_audio"]["data"], "AAAA")
        self.assertEqual(audio["input_audio"]["format"], "wav")

    def test_parse_valid_json(self):
        raw = (
            '{"transcript":"Paris","matched":["Paris"],"missed":["France"],'
            '"incorrect":[],"suggested_rating":3,"coaching_note":"Good."}'
        )
        result = parse_result(raw)
        self.assertEqual(result.transcript, "Paris")
        self.assertEqual(result.matched, ["Paris"])
        self.assertEqual(result.missed, ["France"])
        self.assertEqual(result.suggested_rating, 3)
        self.assertEqual(result.suggested_rating_label, "Good")

    def test_parse_code_fenced_json(self):
        raw = '```json\n{"transcript":"x","suggested_rating":4}\n```'
        result = parse_result(raw)
        self.assertEqual(result.suggested_rating, 4)
        self.assertEqual(result.coaching_note, "")

    def test_parse_legacy_field_names(self):
        raw = (
            '{"transcript":"x","matched_points":["a"],"missed_points":["b"],'
            '"inaccuracies":["c"],"short_feedback":"note","suggested_rating":"2"}'
        )
        result = parse_result(raw)
        self.assertEqual(result.matched, ["a"])
        self.assertEqual(result.missed, ["b"])
        self.assertEqual(result.incorrect, ["c"])
        self.assertEqual(result.coaching_note, "note")
        self.assertEqual(result.suggested_rating, 2)

    def test_rating_is_clamped_and_invalid_defaults_to_good(self):
        self.assertEqual(parse_result('{"suggested_rating": 99}').suggested_rating, 4)
        self.assertEqual(parse_result('{"suggested_rating": -2}').suggested_rating, 1)
        self.assertEqual(parse_result('{"suggested_rating": "bad"}').suggested_rating, 3)
        self.assertEqual(parse_result('{"suggested_rating": true}').suggested_rating, 3)

    def test_lists_are_capped(self):
        items = ",".join(f'"item{i}"' for i in range(30))
        raw = '{"transcript":"x","matched":[' + items + "]}"
        result = parse_result(raw)
        self.assertEqual(len(result.matched), 12)
        self.assertEqual(len(result.matched[0]), len("item0"))

    def test_invalid_json_raises(self):
        with self.assertRaises(GradingParseError):
            parse_result("not json at all")
        with self.assertRaises(GradingParseError):
            parse_result("")

    def test_rating_labels(self):
        self.assertEqual(rating_label(1), "Again")
        self.assertEqual(rating_label(2), "Hard")
        self.assertEqual(rating_label(3), "Good")
        self.assertEqual(rating_label(4), "Easy")


if __name__ == "__main__":
    unittest.main()
