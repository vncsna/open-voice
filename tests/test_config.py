import unittest

from src.config import (
    DEFAULT_CONFIG,
    api_key_from_config,
    normalize_config,
    redact_secret,
)


class ConfigTests(unittest.TestCase):
    def test_defaults(self):
        config = normalize_config(None)
        self.assertEqual(config["model"], "qwen/qwen3.8-omni-flash")
        self.assertEqual(config["feedback_language"], "en")
        self.assertEqual(config["rubric_mode"], "auto")
        self.assertEqual(config["max_audio_seconds"], 600)
        self.assertEqual(config["timeout_seconds"], 600)
        self.assertFalse(config["auto_rate"])
        self.assertTrue(config["auto_flip_on_submit"])
        self.assertEqual(config["openrouter_api_key"], "")

    def test_clamps_and_fallbacks(self):
        config = normalize_config(
            {
                "max_audio_seconds": 999,
                "timeout_seconds": 1,
                "rubric_mode": "bogus",
                "auto_rate": "yes",
                "model": "   ",
                "api_base_url": "https://example.com/v1/",
            }
        )
        self.assertEqual(config["max_audio_seconds"], 600)
        self.assertEqual(
            normalize_config({"max_audio_seconds": 9999})["max_audio_seconds"], 600
        )
        self.assertEqual(config["timeout_seconds"], 5)
        self.assertEqual(
            normalize_config({"timeout_seconds": 9999})["timeout_seconds"], 600
        )
        self.assertEqual(config["rubric_mode"], "auto")
        self.assertTrue(config["auto_rate"])
        self.assertEqual(config["model"], DEFAULT_CONFIG["model"])
        self.assertEqual(config["api_base_url"], "https://example.com/v1")

    def test_env_override_wins(self):
        config = normalize_config({"openrouter_api_key": "config-key"})
        self.assertEqual(api_key_from_config(config, {}), "config-key")
        self.assertEqual(
            api_key_from_config(config, {"OPENROUTER_API_KEY": "env-key"}),
            "env-key",
        )

    def test_redact(self):
        self.assertEqual(redact_secret("bad sk-secret", "sk-secret"), "bad [redacted]")
        self.assertEqual(redact_secret("nothing", ""), "nothing")


if __name__ == "__main__":
    unittest.main()
