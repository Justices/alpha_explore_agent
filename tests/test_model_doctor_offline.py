"""Local Doctor diagnostics remain secret-safe and network-free."""

import unittest
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from alpha_research.agents.doctor import check_registered_roles
from alpha_research.agents.registry import (
    bundled_registry_path, load_registry, load_role_profile,
    select_registered_backends,
)


def deepseek_roles():
    return select_registered_backends(
        load_role_profile(),
        load_registry(bundled_registry_path()),
        assignments={
            "research_lead": "deepseek",
            "research_executor": "deepseek",
        },
    )


class DoctorOfflineTests(unittest.TestCase):
    def test_claude_custom_endpoint_diagnostics_without_secret_values(self):
        profile = select_registered_backends(
            load_role_profile(), load_registry(bundled_registry_path()),
            assignments={"research_lead": "claude-code", "research_executor": "claude-code"},
        )
        def doctor(environ):
            return check_registered_roles(profile, environ=environ,
                                          which=lambda *args, **kwargs: "claude.exe")
        base = {"ANTHROPIC_BASE_URL": "https://private-fixture.invalid"}
        missing = doctor(base)
        self.assertEqual(missing["status"], "BLOCKED_LOCAL")
        for auth in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
            ready = doctor({**base, auth: "private-secret-fixture"})
            self.assertEqual(ready["status"], "READY_LOCAL")
            self.assertIn("CUSTOM_ENDPOINT_CONFIGURED", ready["roles"]["research_lead"]["reason"])
            self.assertNotIn("private-fixture", str(ready))
            self.assertNotIn("private-secret-fixture", str(ready))
            self.assertFalse(ready["provider_invoked"])
        self.assertEqual(doctor({})["status"], "READY_LOCAL")

    def test_doctor_reuses_cc_switch_settings_without_export(self):
        profile = select_registered_backends(
            load_role_profile(), load_registry(bundled_registry_path()),
            assignments={"research_lead": "claude-code", "research_executor": "claude-code"},
        )
        with TemporaryDirectory() as directory:
            path = Path(directory) / ".claude" / "settings.json"
            path.parent.mkdir()
            def doctor():
                return check_registered_roles(
                    profile, environ={"HOME": directory, "USERPROFILE": directory},
                    which=lambda *args, **kwargs: "claude.exe")
            path.write_text(json.dumps({"env": {
                "ANTHROPIC_BASE_URL": "https://private-fixture.invalid",
                "ANTHROPIC_AUTH_TOKEN": "private-secret-fixture"
            }}), encoding="utf-8")
            result = doctor()
            self.assertEqual(result["status"], "READY_LOCAL")
            self.assertIn("CUSTOM_ENDPOINT_CONFIGURED", result["roles"]["research_lead"]["reason"])
            self.assertNotIn("private-fixture", str(result))
            self.assertNotIn("private-secret-fixture", str(result))
            path.write_text("{private-invalid", encoding="utf-8")
            result = doctor()
            self.assertEqual(result["status"], "BLOCKED_LOCAL")
            self.assertEqual(result["roles"]["research_lead"]["reason"], "CLAUDE_USER_SETTINGS_UNREADABLE")
            self.assertNotIn("private-invalid", str(result))

    def test_sdk_diagnostics_distinguish_missing_package_and_missing_credentials(self):
        configured = {"DEEPSEEK_API_KEY": "private-test-value"}
        for installed, env, reason in (
            (True, configured, None),
            (True, {}, "DEEPSEEK_API_KEY"),
            (False, configured, "OpenAI Python SDK not installed"),
        ):
            with self.subTest(installed=installed, configured=bool(env)), patch(
                "alpha_research.agents.doctor._openai_sdk_present", return_value=installed
            ):
                result = check_registered_roles(deepseek_roles(), environ=env)
                self.assertEqual(result["status"], "BLOCKED_LOCAL" if reason else "READY_LOCAL")
                self.assertFalse(result["provider_invoked"])
                self.assertFalse(result["brain_invoked"])
                self.assertFalse(result["remote_health_verified"])
                self.assertNotIn("private-test-value", str(result))
                for role in ("research_lead", "research_executor"):
                    row = result["roles"][role]
                    self.assertEqual(row["ready_local"], reason is None)
                    if reason:
                        self.assertIn(reason, row["reason"])
                    if not installed:
                        self.assertNotIn("environment missing", row["reason"])
if __name__ == "__main__":
    unittest.main()
