"""Offline metadata, launch selection and configuration must have no external effects."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from alpha_research.application.task_configuration import (
    checked_selection,
    listed_models,
    registry_path,
    initialize_research_config,
)


class PreflightTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.arguments = []

    def test_registered_choices_are_public_metadata_without_secrets(self):
        entries = listed_models(self.arguments)
        names = {row["id"] for row in entries["entries"]}
        self.assertTrue({"codex", "glm", "kimi", "deepseek"} <= names)
        self.assertFalse(entries["provider_invoked"])
        self.assertNotIn("offline-secret", json.dumps(entries))

    def test_launch_rejects_missing_or_unknown_roles_before_side_effect(self):
        for selection in (
            {},
            {"lead": "glm"},
            {"lead": "unknown", "executor": "kimi"},
            {"lead": "glm", "executor": "unknown"},
            {"lead": "../injection", "executor": "kimi"},
        ):
            with self.subTest(selection=selection):
                with self.assertRaises(ValueError):
                    checked_selection(selection, self.arguments)

    def test_api_credentials_must_be_local_but_are_never_exposed(self):
        with patch.dict(
            os.environ, {"ZAI_API_KEY": "offline-secret", "MOONSHOT_API_KEY": "offline-secret"}
        ):
            ready = checked_selection({"lead": "glm", "executor": "kimi"}, self.arguments)
        self.assertEqual(ready["lead"], "glm")
        self.assertEqual(ready["executor"], "kimi")
        self.assertEqual(len(ready["profile_sha256"]), 64)
        self.assertNotIn("offline-secret", json.dumps(ready))
        with patch.dict(os.environ, {"ZAI_API_KEY": "", "MOONSHOT_API_KEY": ""}):
            with self.assertRaisesRegex(ValueError, "本地条件"):
                checked_selection({"lead": "glm", "executor": "kimi"}, self.arguments)

    def test_explicit_registry_overrides_default_and_changes_fingerprint(self):
        baseline = listed_models(self.arguments)
        self.assertTrue(baseline["entries"])
        source = registry_path(self.arguments)
        customized = json.loads(source.read_text(encoding="utf-8"))
        altered = self.root / "custom-registry.json"
        altered.write_text(json.dumps(customized), encoding="utf-8")
        with patch.dict(os.environ, {"ZAI_API_KEY": "offline", "MOONSHOT_API_KEY": "offline"}):
            before = checked_selection({"lead": "glm", "executor": "kimi"}, self.arguments)
            customized["entries"]["glm"]["model"] = "glm-offline-fixture-new"
            altered.write_text(json.dumps(customized), encoding="utf-8")
            new_args = [*self.arguments, "--registry", str(altered)]
            after = checked_selection({"lead": "glm", "executor": "kimi"}, new_args)
        self.assertNotEqual(before["profile_sha256"], after["profile_sha256"])
        self.assertEqual(registry_path(new_args), altered.resolve())

    def test_default_configuration_has_no_side_effects_and_custom_input_is_read_only(self):
        path = self.root / "custom.json"
        self.assertIsNone(initialize_research_config([])["scope"]["region"])
        with self.assertRaises(ValueError):
            initialize_research_config(["--config", str(path)])
        self.assertFalse(path.exists())
        for payload in ("{", '{"scope":{"region":"USA"}}'):
            with self.subTest(payload=payload):
                path.write_text(payload, encoding="utf-8")
                if payload == "{":
                    with self.assertRaises(ValueError):
                        initialize_research_config(["--config", str(path)])
                else:
                    config = initialize_research_config(["--config", str(path)])
                    self.assertEqual(config["scope"]["region"], "USA")
                self.assertEqual(path.read_text(encoding="utf-8"), payload)
