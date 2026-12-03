"""P2 CLI runtime context: one held lock, one gateway/agent identity."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from tests.runtime_fixture import controlled_execution_resources
from alpha_research.domain.execution import ExecutionContext
from alpha_research.domain.outcomes import WorkflowOutcome, Disposition

from alpha_research.errors import ResearchControlError
from alpha_research.application.controlled_execution import ControlledResearchExecution
from alpha_research.state.writer_lock import SingleWriterLock


class RuntimeContextTests(unittest.TestCase):
    def test_active_cli_context_passes_same_references_without_creating_session(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            gateway, model = object(), object()
            config = {"scope": {"region": "CHN"}}
            resources = controlled_execution_resources(root, config, gateway, model)
            with self.assertRaisesRegex(ResearchControlError, "already-acquired"):
                ControlledResearchExecution(resources)
            with resources.lock:
                runtime = ControlledResearchExecution(resources)
                with patch("alpha_research.application.controlled_execution.ResearchAgentFactory") as factory:
                    outcome = WorkflowOutcome.create("regular", Disposition.COMPLETED,
                        "synthetic", result={"status": "synthetic"})
                    factory.return_value.create.return_value.run.return_value = outcome
                    factory.return_value.create.return_value.session_ref = root / "execution.json"
                    args = SimpleNamespace(objective="offline", region="CHN", dataset=None,
                        max_batches=1, ppa=False, category=None, delay=1, universe=None)
                    context = ExecutionContext(binding=SimpleNamespace(task_id="a" * 32, bind_research_identity=lambda value: None))
                    result = runtime.execute("run-campaign", args, gateway=gateway, execution_context=context)
                    self.assertEqual(result["status"], "synthetic")
                    factory.assert_called_once()
                    self.assertEqual(factory.call_args.args[1], config)
                    self.assertIs(factory.call_args.args[2], gateway)
                    self.assertIs(factory.call_args.args[3], model)
                    self.assertIs(factory.return_value.create.call_args.kwargs["execution_context"], context)
                    self.assertEqual(factory.call_args.args[0], root)
            with self.assertRaisesRegex(ResearchControlError, "already-acquired"):
                ControlledResearchExecution(resources)

    def test_lock_for_another_state_root_must_not_be_reused(self):
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            resources = controlled_execution_resources(first, {}, object(), object())
            wrong = SingleWriterLock(Path(second) / "state" / "agent.lock")
            with wrong:
                resources.lock = wrong
                with self.assertRaisesRegex(ResearchControlError, "already-acquired"):
                    ControlledResearchExecution(resources)


if __name__ == "__main__":
    unittest.main()
