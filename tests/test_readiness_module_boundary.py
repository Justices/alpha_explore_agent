"""Readiness modules preserve original contracts and cannot authorize IO."""
import tempfile
import unittest
from pathlib import Path

from alpha_research.orchestration.control.service import ControlTaskService
from alpha_research.orchestration.evidence.provider_audit import inspect_provider_plan
from alpha_research.orchestration.evidence.provider_audit import (inspect_provider_metering,
)
from alpha_research.orchestration.evidence.provider_audit import (inspect_signed_provider_readback,
)
from alpha_research.orchestration.evidence.catalog_audit import (inspect_brain_catalog_frame,
)
from alpha_research.orchestration.release.readiness import inspect_readiness_release
from alpha_research.orchestration.release.rehearsal import run_offline_canary


class ResearchReadinessBoundaryTests(unittest.TestCase):
    def test_release_is_negative_only_and_never_writes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            orchestrator = ControlTaskService(root)
            task_id = orchestrator.create("super", {
                "objective": "offline readiness boundary",
                "region": "USA", "delay": 1, "universe": "TOP3000",
            },)["task_id"]
            before = sorted(root.rglob("*"))
            report = inspect_readiness_release(orchestrator, task_id)
            self.assertEqual(report["status"], "READINESS_PRODUCTION_BLOCKED")
            self.assertEqual(report["audit_mode"], "READ_ONLY")
            for flag in ("production_authorized", "permission_to_dispatch",
                         "model_call_authorized", "brain_read_authorized",
                         "brain_simulation_authorized",
                         "alpha_submission_authorized",
                         "automatic_retry_allowed",):
                self.assertIs(report[flag], False)
            self.assertEqual(before, sorted(root.rglob("*")))


if __name__ == "__main__":
    unittest.main()
