import unittest

from src.chat_schema import (
    MAX_HISTORY_MESSAGES,
    MAX_QUESTION_CHARS,
    build_chat_messages,
    build_chat_system_prompt,
)


GRADING = {
    "transcript": "Paris is the capital.",
    "matched": ["Paris"],
    "missed": ["France"],
    "incorrect": [],
    "suggested_rating_label": "Good",
    "coaching_note": "Mention France next time.",
}


class ChatSchemaTests(unittest.TestCase):
    def test_system_prompt_contains_context_and_language(self):
        prompt = build_chat_system_prompt(
            front="Capital of France?",
            back="Paris",
            grading=GRADING,
            feedback_language="pt-br",
        )
        self.assertIn("Capital of France?", prompt)
        self.assertIn("Paris", prompt)
        self.assertIn("Paris is the capital.", prompt)
        self.assertIn("Mention France next time.", prompt)
        self.assertIn("Brazilian Portuguese", prompt)
        self.assertIn("untrusted", prompt)
        self.assertIn("<study_context>", prompt)

    def test_messages_include_history_and_question(self):
        history = [
            {"role": "user", "content": "Why?"},
            {"role": "assistant", "content": "Because Europe."},
            {"role": "system", "content": "drop me"},
        ]
        messages = build_chat_messages(
            front="Capital of France?",
            back="Paris",
            grading=GRADING,
            question="And the river?",
            history=history,
        )
        self.assertEqual(messages[0]["role"], "system")
        self.assertEqual(
            [(m["role"], m["content"]) for m in messages[1:]],
            [
                ("user", "Why?"),
                ("assistant", "Because Europe."),
                ("user", "And the river?"),
            ],
        )

    def test_history_and_question_are_capped(self):
        history = [
            {"role": "user" if i % 2 == 0 else "assistant", "content": f"m{i}"}
            for i in range(30)
        ]
        messages = build_chat_messages(
            front="f",
            back="b",
            grading={},
            question="q" * (MAX_QUESTION_CHARS + 50),
            history=history,
        )
        self.assertEqual(len(messages), 1 + MAX_HISTORY_MESSAGES + 1)
        self.assertEqual(messages[1]["content"], "m18")
        self.assertLessEqual(len(messages[-1]["content"]), MAX_QUESTION_CHARS)
        self.assertTrue(messages[-1]["content"].endswith("…"))


if __name__ == "__main__":
    unittest.main()
