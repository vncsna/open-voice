import logging
import unittest

from src.addon_log import get_logger


class AddonLogTests(unittest.TestCase):
    def test_get_logger_returns_logger(self):
        logger = get_logger("open_voice.audio_client")
        self.assertIsInstance(logger, logging.Logger)

    def test_get_logger_default_name(self):
        self.assertIsInstance(get_logger(), logging.Logger)


if __name__ == "__main__":
    unittest.main()
