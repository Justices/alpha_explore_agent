"""Offline metadata, launch selection and configuration must have no external effects."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from alpha_research.agents.registry import load_registry
from alpha_research.application.database_application import DatabaseApplication
from alpha_research.cli_commands.parser import build_parser
from alpha_research.state.fingerprint import fingerprint_json

from alpha_research.application.task_configuration import (
    TaskConfiguration,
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
                    TaskConfiguration(arguments=self.arguments).snapshot(selection)

    def test_api_credentials_must_be_local_but_are_never_exposed(self):
        with patch.dict(
            os.environ, {"ZAI_API_KEY": "offline-secret", "MOONSHOT_API_KEY": "offline-secret"}
        ):
            ready = TaskConfiguration(arguments=self.arguments).snapshot({"lead": "glm", "executor": "kimi"})["selection"]
        self.assertEqual(ready["lead"], "glm")
        self.assertEqual(ready["executor"], "kimi")
        self.assertEqual(len(ready["profile_sha256"]), 64)
        self.assertNotIn("offline-secret", json.dumps(ready))
        with patch.dict(os.environ, {"ZAI_API_KEY": "", "MOONSHOT_API_KEY": ""}):
            with self.assertRaisesRegex(ValueError, "本地条件"):
                TaskConfiguration(arguments=self.arguments).snapshot({"lead": "glm", "executor": "kimi"})

    def test_explicit_registry_overrides_default_and_changes_fingerprint(self):
        baseline = listed_models(self.arguments)
        self.assertTrue(baseline["entries"])
        source = registry_path(self.arguments)
        customized = json.loads(source.read_text(encoding="utf-8"))
        altered = self.root / "custom-registry.json"
        altered.write_text(json.dumps(customized), encoding="utf-8")
        with patch.dict(os.environ, {"ZAI_API_KEY": "offline", "MOONSHOT_API_KEY": "offline"}):
            before = TaskConfiguration(arguments=self.arguments).snapshot({"lead": "glm", "executor": "kimi"})["selection"]
            customized["entries"]["glm"]["model"] = "glm-offline-fixture-new"
            altered.write_text(json.dumps(customized), encoding="utf-8")
            new_args = [*self.arguments, "--registry", str(altered)]
            after = TaskConfiguration(arguments=new_args).snapshot({"lead": "glm", "executor": "kimi"})["selection"]
        self.assertNotEqual(before["profile_sha256"], after["profile_sha256"])
        self.assertEqual(registry_path(new_args), altered.absolute())

    def test_registration_uses_checked_registry_even_if_file_is_replaced(self):
        path = self.root / "registry.json"
        path.write_bytes(registry_path([]).read_bytes())
        arguments = ["--registry", str(path)]
        store = Mock()
        app = DatabaseApplication(Mock(), TaskConfiguration(arguments=arguments), Mock(), None, register=store)
        args = build_parser().parse_args(["run-super", "--objective", "check", "--region", "USA"])
        roles = {"lead": "glm", "executor": "kimi"}

        def read_then_replace(source):
            current = load_registry(source)
            changed = json.loads(path.read_text(encoding="utf-8"))
            changed["entries"]["glm"]["model"] = "offline-replacement"
            path.write_text(json.dumps(changed), encoding="utf-8")
            return current

        with patch.dict(os.environ, {"ZAI_API_KEY": "offline", "MOONSHOT_API_KEY": "offline"}):
            approved = app.configuration.snapshot(roles)["selection"]
            with patch("alpha_research.application.task_configuration.load_registry", side_effect=read_then_replace) as read:
                queued = dict(task_id="task", launch_id="original", new_admission=True,
                              accepted_at="2026-01-01T00:00:00Z", request_sha256="a" * 64)
                store.register.return_value = queued
                app.supervisor.dispatch.return_value = dict(queued, status="queued")
                receipt = app.start(args, roles)
                app.supervisor.dispatch.assert_called_once_with(queued)
                self.assertEqual(receipt["initial_launch_id"], "original")
                self.assertEqual(receipt["request_sha256"], queued["request_sha256"])
                read.assert_called_once_with(path)
                record = store.register.call_args.args[0]
                saved = record.configuration["model"]
                self.assertEqual(record.spec["business_research_id"], "super:" + record.spec["workspace_id"].replace("-", ""))
                self.assertEqual(fingerprint_json(saved), approved["profile_sha256"])
                with self.assertRaisesRegex(ValueError, "model selection changed"):
                    app.start(args, approved)
                store.register.assert_called_once()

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
