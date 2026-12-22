"""Offline driver checks without any other repository or credentials."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).parent.parent
DRIVER = ROOT / "alpha_research" / "application" / "brain_driver.py"


class TestDriver(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def run_driver(self, commands):
        env = dict(os.environ)
        for key in list(env):
            if key.startswith("ALPHA_RESEARCH_DB_"):
                env.pop(key)
        env["BRAIN_FLOW_HOME"] = str(Path(self.tmp.name) / "absent-reference-repository")
        env["BRAIN_PYTHON"] = str(Path(self.tmp.name) / "absent-interpreter")
        env.pop("BRAIN_CREDENTIALS_FILE", None)
        proc = subprocess.run([sys.executable, str(DRIVER)],
            input="".join(json.dumps(item) + "\n" for item in commands),
            capture_output=True, text=True, env=env, timeout=45)
        return proc, [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]

    def test_driver_starts_without_reference_repository_or_interpreter(self):
        proc, responses = self.run_driver([
            {"cmd": "validate_simulation_settings", "settings": {}},
            {"cmd": "create_simulation"}, {"cmd": "submit_alpha"},
            {"cmd": "shutdown"}])
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(responses[0]["stage"], "ready")
        self.assertFalse(responses[1]["ok"])
        self.assertIn("effective simulation settings", responses[1]["error"])
        self.assertFalse(responses[2]["ok"])
        self.assertFalse(responses[3]["ok"])
        self.assertEqual(responses[4]["stage"], "shutdown")

    def test_missing_platform_credentials_fails_without_network(self):
        proc, responses = self.run_driver([
            {"cmd": "get_dataset_details", "dataset_id": "analyst69"},
            {"cmd": "get_dataset_details", "dataset_id": "analyst69",
             "region": "USA", "delay": 1, "universe": "TOP3000"},
            {"cmd": "shutdown"}])
        self.assertEqual(proc.returncode, 0)
        self.assertFalse(responses[1]["ok"])
        self.assertEqual(responses[1]["error_code"], "CATALOG_REQUEST_REJECTED")
        self.assertEqual(responses[1]["error_stage"], "CATALOG_SCOPE")
        self.assertEqual(responses[2]["error_code"], "CATALOG_DATABASE_UNAVAILABLE")
        self.assertEqual(responses[2]["error_stage"], "CATALOG_SNAPSHOT_READ")
        self.assertEqual(responses[3]["stage"], "shutdown")


if __name__ == "__main__":
    unittest.main()
