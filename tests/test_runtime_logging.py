"""Offline logging transport and protocol regression tests."""

from contextlib import redirect_stdout
import io
import logging
import os
import unittest
from unittest.mock import patch

from alpha_research.observability import (
    configure_logging, get_logger,
)


class RuntimeLoggingTests(unittest.TestCase):
    def setUp(self):
        self.root_logger = logging.getLogger("alpha_runtime")
        self.old_handlers = self.root_logger.handlers[:]
        self.old_level = self.root_logger.level
        self.root_logger.handlers = []
        self.console = io.StringIO()
        configure_logging(stream=self.console, level="INFO")

    def tearDown(self):
        for handler in self.root_logger.handlers[:]:
            self.root_logger.removeHandler(handler)
            handler.close()
        self.root_logger.handlers = self.old_handlers
        self.root_logger.setLevel(self.old_level)

    def test_reconfiguration_preserves_stdout_and_writes_once_without_files(self):
        configure_logging(stream=self.console, level="INFO")
        configure_logging(stream=self.console, level="INFO")
        self.assertFalse(any(isinstance(h, logging.FileHandler) for h in self.root_logger.handlers))
        with redirect_stdout(io.StringIO()) as stdout:
            get_logger("alpha_research.test").info("console-still-works")
        self.assertEqual(stdout.getvalue(), "")
        self.assertEqual(self.console.getvalue().count("console-still-works"), 1)

    def test_redaction_and_safe_exception(self):
        with patch.dict(os.environ, {"DEEPSEEK_API_KEY": "offline-secret-fixture"}):
            logger = get_logger("alpha_research.test")
            logger.info("credential=offline-secret-fixture password=veryprivate")
            try:
                raise ValueError("raw-exception-secret")
            except ValueError:
                logger.exception("controlled failure")
        text = self.console.getvalue()
        self.assertNotIn("offline-secret-fixture", text)
        self.assertNotIn("veryprivate", text)
        self.assertNotIn("raw-exception-secret", text)
        self.assertIn("ValueError", text)

if __name__ == "__main__":
    unittest.main()
