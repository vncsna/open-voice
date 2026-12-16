import base64
import json
import unittest

import src.reviewer_controller as controller_module
from src.grading_schema import GradingResult
from src.reviewer_controller import ReviewerController


class FakeCard:
    def __init__(self, card_id=1, question="Capital of France?", answer="Paris", card_type=0):
        self.id = card_id
        self.question_html = question
        self.answer_html = answer
        self.card_type = card_type

    def question(self):
        return self.question_html

    def answer(self):
        return self.answer_html

    def note_type(self):
        return {"type": self.card_type}


class LegacyFakeCard(FakeCard):
    """Older Anki versions expose card.model()."""

    model = FakeCard.note_type
    note_type = None


class FakeWeb:
    def __init__(self):
        self.evals = []

    def eval(self, js):
        self.evals.append(js)


class FakeReviewer:
    def __init__(self, card):
        self.card = card
        self.web = FakeWeb()
        self.state = "question"
        self.show_answer_calls = 0
        self.answered = []

    def _showAnswer(self):
        self.state = "answer"
        self.show_answer_calls += 1

    def _answerCard(self, ease):
        self.answered.append(ease)


class FakeMW:
    def __init__(self, reviewer):
        self.reviewer = reviewer


class FakePermissions:
    def __init__(self):
        self.allowed = 0

    def allow_next_request(self):
        self.allowed += 1

    def attach(self, page):
        return True


class FakeClient:
    def __init__(self, result=None, error=None):
        self.result = result or GradingResult(
            transcript="Paris",
            matched=["Paris"],
            missed=[],
            incorrect=[],
            suggested_rating=4,
            coaching_note="Spot on.",
        )
        self.error = error
        self.calls = []
        self.chat_answer = "Because Paris is the capital of France."
        self.chat_error = None
        self.chat_calls = []

    def grade(self, wav, **kwargs):
        self.calls.append((wav, kwargs))
        if self.error is not None:
            raise self.error
        return self.result

    def chat(self, messages, **kwargs):
        self.chat_calls.append((messages, kwargs))
        if self.chat_error is not None:
            raise self.chat_error
        return self.chat_answer


class FakeQueryOp:
    """Runs synchronously so controller tests don't need Qt threads."""

    pending = []

    def __init__(self, *, parent, op, success):
        self.parent = parent
        self.op = op
        self.success = success
        self.failure_handler = None

    def without_collection(self):
        return self

    def failure(self, handler):
        self.failure_handler = handler
        return self

    def run_in_background(self):
        FakeQueryOp.pending.append(self)
        try:
            result = self.op(None)
        except Exception as exc:
            if self.failure_handler:
                self.failure_handler(exc)
            return
        self.success(result)


class ControllerTests(unittest.TestCase):
    def setUp(self):
        self._old_query_op = controller_module.QueryOp
        controller_module.QueryOp = FakeQueryOp
        FakeQueryOp.pending = []
        self.card = FakeCard()
        self.reviewer = FakeReviewer(self.card)
        self.mw = FakeMW(self.reviewer)
        self.config = {
            "auto_flip_on_submit": True,
            "auto_rate": False,
            "max_audio_seconds": 30,
            "hotkey": "",
            "rubric_mode": "auto",
            "feedback_language": "en",
        }
        self.permissions = FakePermissions()
        self.client = FakeClient()

        def factory(config):
            return self.client

        self.controller = ReviewerController(
            self.mw,
            lambda: self.config,
            client_factory=factory,
            permissions=self.permissions,
        )
        class Reviewer:
            pass

        self.context = Reviewer()
        self.context.web = self.reviewer.web
        self.controller.on_reviewer_did_show_question(self.card)

    def tearDown(self):
        controller_module.QueryOp = self._old_query_op

    def _send(self, message):
        if isinstance(message, dict):
            message = json.dumps(message)
        return self.controller.on_js_message((False, None), message, self.context)

    def test_mic_request_grants_short_window(self):
        handled, response = self._send({"openvoice": "mic-request"})
        self.assertTrue(handled)
        self.assertTrue(json.loads(response)["ok"])
        self.assertEqual(self.permissions.allowed, 1)

    def test_chunk_upload_grades_and_flips(self):
        wav = b"RIFF" + b"\x00" * 100
        encoded = base64.b64encode(wav).decode("ascii")
        handled, response = self._send(
            {
                "openvoice": "audio-chunk",
                "nonce": "abc",
                "index": 0,
                "total": 1,
                "data": encoded,
            }
        )
        self.assertTrue(handled)
        self.assertTrue(json.loads(response)["ok"])
        self.assertEqual(len(self.client.calls), 1)
        sent_wav, kwargs = self.client.calls[0]
        self.assertEqual(sent_wav, wav)
        self.assertEqual(kwargs["front"], "Capital of France?")
        self.assertEqual(kwargs["back"], "Paris")
        self.assertEqual(self.reviewer.show_answer_calls, 1)
        self.assertTrue(any("showPayload" in js for js in self.reviewer.web.evals))
        self.assertTrue(any('"state":"ready"' in js for js in self.reviewer.web.evals))

    def test_legacy_card_model_api_is_supported(self):
        from src.reviewer_controller import card_is_cloze

        legacy = LegacyFakeCard(card_type=1)
        self.assertTrue(card_is_cloze(legacy))
        self.assertFalse(card_is_cloze(FakeCard(card_type=0)))
        self.assertTrue(card_is_cloze(FakeCard(card_type=1)))

    def test_manual_flip_submits_captured_audio(self):
        self._send({"openvoice": "mic-request"})
        self.reviewer.state = "answer"
        self.controller.on_reviewer_did_show_answer(self.card)
        self.assertTrue(
            any("stopAndSubmit" in js for js in self.reviewer.web.evals)
        )
        wav = base64.b64encode(b"RIFF").decode("ascii")
        _, response = self._send(
            {
                "openvoice": "audio-chunk",
                "nonce": "abc",
                "index": 0,
                "total": 1,
                "data": wav,
            }
        )
        self.assertTrue(json.loads(response)["ok"])
        self.assertEqual(len(self.client.calls), 1)
        # Already on the answer side, so no second flip is attempted.
        self.assertEqual(self.reviewer.show_answer_calls, 0)

    def test_unsupported_card_skips_api_and_does_not_flip(self):
        self.reviewer.card = FakeCard(answer="[sound:answer.mp3]")
        wav = base64.b64encode(b"RIFF").decode("ascii")
        handled, response = self._send(
            {
                "openvoice": "audio-chunk",
                "nonce": "abc",
                "index": 0,
                "total": 1,
                "data": wav,
            }
        )
        self.assertTrue(json.loads(response)["ok"])
        self.assertEqual(self.client.calls, [])
        self.assertEqual(self.reviewer.show_answer_calls, 0)
        self.assertTrue(any('"state":"unsupported"' in js for js in self.reviewer.web.evals))

    def test_failure_keeps_audio_for_retry(self):
        self.client.error = controller_module.OpenRouterError(
            "boom", kind="server", retryable=True
        )
        wav = base64.b64encode(b"RIFF").decode("ascii")
        self._send(
            {
                "openvoice": "audio-chunk",
                "nonce": "abc",
                "index": 0,
                "total": 1,
                "data": wav,
            }
        )
        self.assertTrue(any('"state":"error"' in js for js in self.reviewer.web.evals))
        self.client.error = None
        handled, response = self._send({"openvoice": "retry"})
        self.assertTrue(json.loads(response)["ok"])
        self.assertEqual(len(self.client.calls), 2)

    def test_stale_result_is_discarded(self):
        self.controller._token = 1
        self.controller._on_success(0, self.card.id, GradingResult(transcript="stale"))
        self.assertFalse(
            any("stale" in js for js in self.reviewer.web.evals)
        )

    def test_card_change_resets_state(self):
        self.controller._pending = object()
        self.controller._in_flight = True
        old_token = self.controller._token
        self.controller.on_reviewer_did_show_question(FakeCard(card_id=2))
        self.assertGreater(self.controller._token, old_token)
        self.assertIsNone(self.controller._pending)
        self.assertFalse(self.controller._in_flight)

    def test_rate_requires_answer_side(self):
        self.reviewer.state = "answer"
        handled, response = self._send({"openvoice": "rate", "ease": 3})
        self.assertTrue(json.loads(response)["ok"])
        self.assertEqual(self.reviewer.answered, [3])

    def test_invalid_rate_rejected(self):
        self.reviewer.state = "answer"
        _, response = self._send({"openvoice": "rate", "ease": 9})
        self.assertFalse(json.loads(response)["ok"])
        self.assertEqual(self.reviewer.answered, [])

    def test_non_openvoice_messages_not_handled(self):
        handled, _ = self.controller.on_js_message((False, None), "other:thing", self.context)
        self.assertFalse(handled)

    def _grade_successfully(self):
        wav = base64.b64encode(b"RIFF").decode("ascii")
        _, response = self._send(
            {
                "openvoice": "audio-chunk",
                "nonce": "abc",
                "index": 0,
                "total": 1,
                "data": wav,
            }
        )
        self.assertTrue(json.loads(response)["ok"])
        self.reviewer.web.evals.clear()

    def test_chat_after_grading_sends_context_and_emits_ready(self):
        self._grade_successfully()
        handled, response = self._send(
            {"openvoice": "chat", "question": "Why is it the capital?"}
        )
        self.assertTrue(handled)
        self.assertTrue(json.loads(response)["ok"])
        self.assertEqual(len(self.client.chat_calls), 1)
        messages, _ = self.client.chat_calls[0]
        self.assertEqual(messages[0]["role"], "system")
        self.assertIn("Capital of France?", messages[0]["content"])
        self.assertIn("Paris", messages[0]["content"])
        self.assertEqual(messages[-1], {"role": "user", "content": "Why is it the capital?"})
        evals = self.reviewer.web.evals
        self.assertTrue(any('"state":"pending"' in js for js in evals))
        self.assertTrue(any('"state":"ready"' in js for js in evals))
        self.assertTrue(
            any("Because Paris is the capital of France." in js for js in evals)
        )
        self.assertTrue(any("chatUpdate" in js for js in evals))
        self.assertEqual(len(self.controller._chat_history), 2)
        self.assertFalse(self.controller._chat_in_flight)

    def test_chat_reuses_history(self):
        self._grade_successfully()
        self._send({"openvoice": "chat", "question": "First question?"})
        self._send({"openvoice": "chat", "question": "Second question?"})
        self.assertEqual(len(self.client.chat_calls), 2)
        second_messages, _ = self.client.chat_calls[1]
        roles = [(m["role"], m["content"]) for m in second_messages[1:]]
        self.assertEqual(
            roles,
            [
                ("user", "First question?"),
                ("assistant", "Because Paris is the capital of France."),
                ("user", "Second question?"),
            ],
        )

    def test_chat_rejected_before_grading(self):
        _, response = self._send({"openvoice": "chat", "question": "Why?"})
        self.assertFalse(json.loads(response)["ok"])
        self.assertEqual(self.client.chat_calls, [])

    def test_chat_rejects_empty_and_oversized_questions(self):
        self._grade_successfully()
        _, empty = self._send({"openvoice": "chat", "question": "   "})
        _, too_long = self._send({"openvoice": "chat", "question": "x" * 2500})
        self.assertFalse(json.loads(empty)["ok"])
        self.assertFalse(json.loads(too_long)["ok"])
        self.assertEqual(self.client.chat_calls, [])

    def test_chat_rejects_concurrent_request(self):
        self._grade_successfully()
        self.controller._chat_in_flight = True
        _, response = self._send({"openvoice": "chat", "question": "Why?"})
        self.assertFalse(json.loads(response)["ok"])
        self.assertEqual(self.client.chat_calls, [])

    def test_chat_failure_emits_error(self):
        self._grade_successfully()
        self.client.chat_error = controller_module.OpenRouterError(
            "boom", kind="server", retryable=True
        )
        _, response = self._send({"openvoice": "chat", "question": "Why?"})
        self.assertTrue(json.loads(response)["ok"])
        evals = self.reviewer.web.evals
        self.assertTrue(
            any('"state":"error"' in js and "boom" in js for js in evals)
        )
        self.assertEqual(self.controller._chat_history, [])
        self.assertFalse(self.controller._chat_in_flight)

    def test_stale_chat_result_is_discarded(self):
        self._grade_successfully()
        old_token = self.controller._chat_token
        self.reviewer.card = FakeCard(card_id=2)
        self.controller.on_reviewer_did_show_question(self.reviewer.card)
        self.reviewer.web.evals.clear()
        self.controller._on_chat_success(old_token, 1, "Why?", "stale answer")
        self.assertFalse(any("stale answer" in js for js in self.reviewer.web.evals))
        self.assertEqual(self.controller._chat_history, [])

    def test_card_change_resets_chat_state(self):
        self._grade_successfully()
        self._send({"openvoice": "chat", "question": "Why?"})
        self.assertEqual(len(self.controller._chat_history), 2)
        self.controller.on_reviewer_did_show_question(FakeCard(card_id=2))
        self.assertEqual(self.controller._chat_history, [])
        self.assertIsNone(self.controller._chat_context)
        self.assertFalse(self.controller._chat_in_flight)


if __name__ == "__main__":
    unittest.main()
