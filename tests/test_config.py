"""System defaults and configurable research settings."""
import json
import tempfile
import unittest
from pathlib import Path

from alpha_research.application.task_configuration import TaskConfiguration
from alpha_research.config import (
    DEFAULT_CONFIG, ConfigError, load_config,
)


class SystemConfigTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / "config" / "nastu_quant.json"

    def test_default_template_matches_the_single_code_owned_default(self):
        template = Path(__file__).resolve().parents[1] / "config.example.json"
        expected = {key: value for key, value in DEFAULT_CONFIG.items()
                    if key != "model"}
        self.assertEqual(json.loads(template.read_text(encoding="utf-8")),
                         expected)

    def test_missing_default_config_uses_memory_without_creating_files(self):
        config = load_config(self.path)
        self.assertFalse(self.path.exists())
        self.assertEqual(config, DEFAULT_CONFIG)
        self.assertIn("model_governance", config)
        self.assertEqual(config["model"], DEFAULT_CONFIG["model"])

    def test_review_freshness_is_validated_and_frozen_without_changing_gates(self):
        self.path.parent.mkdir(parents=True)
        task = TaskConfiguration(arguments=("--config", str(self.path)))
        for raw, expected in (({}, 3600), ({"review_freshness_seconds": 60}, 60)):
            self.path.write_text(json.dumps(dict(raw, gate={})), encoding="utf-8")
            effective = task.snapshot(None)["config"]
            self.assertEqual(effective["review_freshness_seconds"], expected)
            self.assertEqual(effective["gate"], DEFAULT_CONFIG["gate"])
        for invalid in (None, False, True, 0, -1, "60", 1.2, [], {}):
            self.path.write_text(json.dumps({"review_freshness_seconds": invalid}), encoding="utf-8")
            with self.subTest(value=invalid), self.assertRaisesRegex(ConfigError, "review_freshness_seconds"):
                load_config(self.path)

    def test_scope_is_preserved_and_fixed_sections_are_restored(self):
        raw = {
            "scope": {
                "region": "USA", "dataset_id": "analyst10",
                "category": "ANALYST", "delay": 1, "universe": "TOP3000",
            },
            "gate": {"sharpe_min": -999},
            "preferred": {"weight_max": 999},
            "auth": {"mode": "manual", "credential_env": "WRONG_ENV"},
            "knowledge": {"field_root": "C:/user/override"},
            "model_governance": {
                "max_calls": 1, "max_reported_tokens": 1, "failover": "automatic",
            },
            "probe": {"windows": []},
            "exec": {"multisim_wait_threshold_s": 0},
            "model": {"provider": "untrusted-inline-provider"},
            "user_defined_section": {"unexpected": True},
        }
        self.path.parent.mkdir(parents=True)
        self.path.write_text(json.dumps(raw), encoding="utf-8")

        config = load_config(self.path)

        self.assertEqual(config["scope"]["region"], "USA")
        self.assertEqual(config["scope"]["dataset_id"], "analyst10")
        self.assertEqual(config["scope"]["category"], "ANALYST")
        self.assertEqual(config["scope"]["delay"], 1)
        self.assertEqual(config["scope"]["universe"], "TOP3000")
        for section in ("gate", "preferred", "auth", "model", "knowledge",
                        "model_governance", "probe", "exec"):
            self.assertEqual(config[section], DEFAULT_CONFIG[section])
        self.assertEqual(config["model"], DEFAULT_CONFIG["model"])
        self.assertNotIn("user_defined_section", config)
        persisted = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(persisted, raw)

    def test_unknown_scope_keys_fail_closed_without_overwriting_file(self):
        self.path.parent.mkdir(parents=True)
        original = json.dumps({"scope": {"region": "USA", "unknown": "value"}})
        self.path.write_text(original, encoding="utf-8")
        with self.assertRaisesRegex(ConfigError, "unsupported research scope keys"):
            load_config(self.path)
        self.assertEqual(self.path.read_text(encoding="utf-8"), original)

    def test_explicit_diagnostic_budget_survives_reload(self):
        self.path.parent.mkdir()
        self.path.write_text(json.dumps({"scope": {"region": "USA"}, "field_diagnostics": {
            "max_probes": 12, "production_reserve": 6, "ttl_days": 3}}), encoding="utf-8")
        self.assertEqual(load_config(self.path)["field_diagnostics"],
                         {"max_probes": 12, "production_reserve": 6, "ttl_days": 3})
        content = json.dumps({"field_diagnostics": {"max_probes": -1}})
        self.path.write_text(content, encoding="utf-8")
        with self.assertRaises(ConfigError):
            load_config(self.path)
        self.assertEqual(self.path.read_text(encoding="utf8"), content)

    def test_explicit_missing_path_can_remain_missing(self):
        with self.assertRaises(FileNotFoundError):
            load_config(self.path, initialize=False)
        self.assertFalse(self.path.exists())

    def test_deployment_config_cannot_override_fixed_sections(self):
        config = {
            "scope": {"region": "CHN"},
            "gate": {"sharpe_min": 0},
            "model_governance": {"max_calls": 1},
        }
        self.path.parent.mkdir()
        self.path.write_text(json.dumps(config), encoding="utf8")
        saved = load_config(self.path)
        self.assertEqual(saved["scope"]["region"], "CHN")
        self.assertEqual(saved["gate"], DEFAULT_CONFIG["gate"])
        self.assertEqual(saved["model_governance"], DEFAULT_CONFIG["model_governance"])
        self.assertEqual(saved["model"], DEFAULT_CONFIG["model"])


if __name__ == "__main__":
    unittest.main()
