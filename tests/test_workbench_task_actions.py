"""Generation-bound Workbench mutations and recovery target safety (offline)."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch
import unittest

from alpha_research.application.queries.task_actions import action_projection, resolve_task_action
from alpha_research.domain.research_contract import RESEARCH_CONTRACT_VERSION
from workbench.application.commands import WorkbenchCommands


class WorkbenchTaskActionTests(unittest.TestCase):
    def row(self, **changes):
        return {"task_id": "a" * 32, "launch_id": "b" * 32, "revision": "c" * 64,
                "workflow": "regular", "status": "exited",
                "research_contract_version": RESEARCH_CONTRACT_VERSION,
                "models": {"lead": "lead", "executor": "executor"}, **changes}

    def test_unversioned_history_is_read_only(self):
        binding = Mock()
        projected = action_projection(self.row(launch_id=None), binding)
        self.assertEqual(projected["available_actions"], [])
        self.assertEqual(projected["recovery_choices"], [])
        binding.owns.assert_not_called()

    def test_campaign_action_rejects_stale_evidence(self):
        with TemporaryDirectory() as directory:
            binding = Mock(root=Path(directory).resolve())
            binding.owns.return_value = True
            campaign = {"path": str(binding.root / "campaign.json"), "campaign_id": "d" * 32,
                        "campaign_revision": "e" * 64, "status": "partial",
                        "contract_compatible": True, "resumable": True, "has_summary": True}
            row = self.row()
            with patch("alpha_research.application.queries.task_actions.ResearchProgressQuery") as query:
                query.return_value.campaigns.return_value = [campaign]
                projected = action_projection(row, binding)
                token = projected["action_tokens"]["resume"]
                self.assertEqual(resolve_task_action(row, binding, "resume", action_token=token),
                                 campaign["campaign_id"])
                with self.assertRaises(ValueError):
                    resolve_task_action(row, binding, "resume")
                campaign["campaign_revision"] = "f" * 64
                with self.assertRaises(ValueError):
                    resolve_task_action(row, binding, "resume", action_token=token)

    def test_unknown_native_recovery_choices_are_opaque_and_versioned(self):
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            native = root / "state/research_v1_1/super_runs"
            native.mkdir(parents=True)
            refs = [native / f"{name}_simulation_intent.json" for name in ("first", "second")]
            for ref in refs:
                ref.touch()
            binding = SimpleNamespace(root=root)
            row = self.row(workflow="super")
            with patch("alpha_research.application.queries.task_actions.TaskRecoveryPlanner") as planner, \
                 patch("alpha_research.application.queries.task_actions.RecoveryInspector") as inspector:
                planner.return_value.command.return_value = (["recover"], "super_recovery")
                inspector.return_value.resolve_target.side_effect = lambda target: target
                inspector.return_value.inspect.side_effect = lambda target: (
                    "super", target, {"status": "OUTCOME_UNKNOWN", "run_id": target.stem}, "f" * 64)
                choices = action_projection(row, binding)["recovery_choices"]
                self.assertEqual(len(choices), 2)
                self.assertTrue(all("target" not in item for item in choices))
                self.assertIsNone(resolve_task_action(row, binding, "stop"))
                with self.assertRaises(ValueError):
                    resolve_task_action(row, binding, "recover")
                self.assertIn(resolve_task_action(row, binding, "recover", choices[0]["token"]),
                              [str(ref) for ref in refs])
                with self.assertRaises(ValueError):
                    resolve_task_action({**row, "launch_id": "1" * 32}, binding, "recover", choices[0]["token"])

    def test_stale_task_revision_is_rejected_before_any_execution(self):
        workspace = Mock()
        query = Mock()
        workspace.read_queries.return_value.__enter__ = Mock(return_value=query)
        workspace.read_queries.return_value.__exit__ = Mock(return_value=False)
        row = self.row()
        query.tasks.load.return_value = row
        with self.assertRaisesRegex(ValueError, "状态版本"):
            WorkbenchCommands(workspace).execute("/api/tasks", {
                "action": "stop", "task_id": row["task_id"], "launch_id": row["launch_id"],
                "revision": "0" * 64}, None)
        workspace.open.assert_not_called()
        workspace.request_stop.assert_not_called()


if __name__ == "__main__":
    unittest.main()
