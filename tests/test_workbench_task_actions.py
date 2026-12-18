"""Generation-bound Workbench mutations and recovery target safety (offline)."""
from pathlib import Path
from tempfile import TemporaryDirectory
from alpha_research.simulation.repository import IntentRepository
from alpha_research.state.workspaces import WorkspaceBinding
from alpha_research.state.store import atomic_write_json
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
            row = self.row(workflow="super")
            binding = WorkspaceBinding(Path(directory).resolve(), row["task_id"])
            root = binding.root
            native = root / "state/research_v1_1/super_runs"
            native.mkdir(parents=True)
            repository = IntentRepository(root)
            refs = [native / f"{name}_simulation_intent.json" for name in ("first", "second")]
            for ref in refs:
                repository.create(ref, workflow="super", run_id=ref.stem, batch_id="batch",
                                  request={"selection": "x", "combo": "y"}, settings={"region": "USA"})
                repository.transition(ref, expected_status="PREPARED", status="POSTING")
                repository.transition(ref, expected_status="POSTING", status="OUTCOME_UNKNOWN")
            choices = action_projection(row, binding)["recovery_choices"]
            self.assertEqual(len(choices), 2)
            self.assertTrue(all("target" not in item for item in choices))
            self.assertIsNone(resolve_task_action(row, binding, "stop"))
            with self.assertRaises(ValueError):
                resolve_task_action(row, binding, "recover")
            target = Path(resolve_task_action(row, binding, "recover", choices[0]["token"]))
            self.assertIn(target, refs)
            for changed in ({"launch_id": "1" * 32}, {"revision": "2" * 64}):
                with self.assertRaises(ValueError):
                    resolve_task_action({**row, **changed}, binding, "recover", choices[0]["token"])
            # Changing a reference without changing the status must invalidate
            # the original capability. Invalid request digests cannot authorize recovery.
            saved = repository.load(target).snapshot
            saved["response_ref"] = str(target.with_name("changed-response.json"))
            atomic_write_json(target, saved)
            with self.assertRaises(ValueError):
                resolve_task_action(row, binding, "recover", choices[0]["token"])
            saved["request"]["selection"] = "changed"
            atomic_write_json(target, saved)
            self.assertEqual(len(action_projection(row, binding)["recovery_choices"]), 1)

    def test_native_recovery_cannot_select_other_workspace_or_prepared_intent(self):
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            row = self.row(workflow="super")
            own = WorkspaceBinding(root, row["task_id"])
            other = WorkspaceBinding(root, "d" * 32)
            for binding in (own, other):
                folder = binding.root / "state/research_v1_1/super_runs"
                folder.mkdir(parents=True)
                path = folder / "run_simulation_intent.json"
                repository = IntentRepository(binding.root)
                repository.create(path, workflow="super", run_id="run", batch_id="batch",
                                  request={"selection": "x", "combo": "y"}, settings={})
                if binding == other:
                    repository.transition(path, expected_status="PREPARED", status="POSTING")
                    foreign = path
            self.assertEqual(action_projection(row, own)["recovery_choices"], [])
            projected = action_projection({**row, "outcome": {"simulation_intent_ref": str(foreign)}}, own)
            self.assertEqual(projected["recovery_choices"], [])
            self.assertNotIn("recover", projected["available_actions"])

    def test_attribution_command_rechecks_ledger_under_task_lock(self):
        from contextlib import nullcontext
        workspace, query = Mock(), Mock()
        workspace.read_queries.side_effect = lambda: nullcontext(query)
        workspace.queue.return_value = {"active": []}
        application = workspace.open.return_value
        supervisor = application.supervisor
        supervisor.lock = nullcontext()
        supervisor.queue_snapshot.return_value = {"active": []}
        row = self.row()
        campaign = {"path": "campaign", "campaign_id": "a" * 32, "campaign_revision": "r1",
                    "contract_compatible": True, "status": "partial",
                    "model_preflight": {"attribution_ready": 1, "pending": []}}
        for read in (query, application.queries):
            read.observed_task.return_value = row
        for tasks in (query.tasks, supervisor.tasks):
            tasks.load.return_value = row
            tasks.binding.return_value.owns.return_value = True
        with patch("alpha_research.application.queries.task_actions.ResearchProgressQuery") as progress:
            campaigns = progress.return_value.campaigns
            campaigns.return_value = [campaign]
            token = action_projection(row, query.tasks.binding())["action_tokens"]["attribute"]
            request = {k: row[k] for k in ("task_id", "launch_id", "revision")}
            request.update(action="attribute", action_token=token)
            code, _ = WorkbenchCommands(workspace).execute("/api/tasks", request, None)
            self.assertEqual(code, 202)
            application.resume.assert_called_once_with(row["task_id"], campaign["campaign_id"], "regular",
                                                        continuous=False, attribution_only=True)
            campaigns.side_effect = [[campaign], [{**campaign, "model_preflight": {
                "global_error": "unsettled", "attribution_ready": 0}}]]
            with self.assertRaises(ValueError):
                WorkbenchCommands(workspace).execute("/api/tasks", request, None)
            self.assertEqual(application.resume.call_count, 1)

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
