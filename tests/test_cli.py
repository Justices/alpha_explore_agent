import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch
from tests.runtime_fixture import admitted_cli_runtime
from alpha_research.domain.outcomes import WorkflowOutcome, Disposition

ROOT = Path(__file__).parent.parent


def cli(*args):
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT)
    return subprocess.run([sys.executable, "-m", "alpha_research", *args],
                          cwd=ROOT, env=env, capture_output=True, text=True,
                          timeout=10)


class TestCli(unittest.TestCase):
    def test_super_launch_does_not_initialize_the_regular_research_cache(self):
        sys.path.insert(0, str(ROOT))
        from alpha_research import cli as entry
        with tempfile.TemporaryDirectory() as temp:
            config = Path(temp) / "config.json"
            config.write_text(json.dumps({"model": {}}), encoding="utf-8")
            with admitted_cli_runtime(), patch.object(entry, "build_model_runtime") as build, patch.object(entry, "Gateway"), \
                    patch("alpha_research.application.agent_composition.build_regular_batch_runner") as regular, \
                    patch("alpha_research.application.agent_composition.ResearchWorkflowFactory") as workflows, \
                    patch.dict(os.environ), redirect_stdout(StringIO()):
                workflows.return_value.create.return_value.execute.return_value = WorkflowOutcome.create(
                    "super", Disposition.COMPLETED, "synthetic", result={"status": "COMPLETED"})
                code = entry.main(["--state-root", temp, "--config", str(config),
                                   "--lead", "deepseek", "--executor", "deepseek",
                                   "run-super", "--region", "GLB", "--objective", "fixture"])
            self.assertEqual(code, 0)
            regular.assert_not_called()
            self.assertIs(workflows.call_args.args[3], build.return_value)

    def test_run_once_reports_local_ppa_eligibility(self):
        sys.path.insert(0, str(ROOT))
        from alpha_research import cli as entry
        with tempfile.TemporaryDirectory() as temp:
            config = Path(temp) / "config.json"
            config.write_text(json.dumps({"scope": {"region": "GLB"}}), encoding="utf-8")
            output = StringIO()
            with admitted_cli_runtime(), patch.object(entry, "build_model_runtime"), patch.object(entry, "Gateway"), \
                    patch("alpha_research.application.agent_composition.build_regular_batch_runner") as agent, patch.dict(os.environ), \
                    redirect_stdout(output):
                agent.return_value.execute.return_value = {
                    "dataset_id": "data", "alpha_ids": ["A1"],
                    "candidate_status": "PENDING_FULL_GATE",
                    "gate": {"A1": {"ppa_eligibility": {"status": "PASS"}}}}
                code = entry.main(["--state-root", temp, "--config", str(config),
                                   "--lead", "deepseek", "--executor", "deepseek",
                                   "run-once", "--objective", "explore PPA"])
            self.assertEqual(code, 0)
            result = json.loads(output.getvalue())
            self.assertEqual(result["gate"]["A1"]["ppa_eligibility"]["status"], "PASS")
            self.assertEqual(result["candidate_status"], "PENDING_FULL_GATE")

    def test_status_and_stop_need_no_platform_session(self):
        with tempfile.TemporaryDirectory() as temp:
            first = cli("--state-root", temp, "status")
            self.assertEqual(first.returncode, 0, first.stderr)
            status = json.loads(first.stdout)
            self.assertFalse(status["stopped"])
            self.assertEqual(status["research_config"]["status"], "missing")
            self.assertEqual(Path(status["research_config"]["path"]),
                             Path(temp) / "config" / "nastu_quant.json")
            self.assertEqual(Path(status["catalog_snapshot_root"]),
                             Path(__file__).resolve().parents[1] / "knowledge")
            stopped = cli("--state-root", temp, "stop")
            self.assertEqual(stopped.returncode, 0, stopped.stderr)
            second = cli("--state-root", temp, "status")
            self.assertTrue(json.loads(second.stdout)["stopped"])
            resumed = cli("--state-root", temp, "resume")
            self.assertEqual(resumed.returncode, 0, resumed.stderr)
            third = cli("--state-root", temp, "status")
            self.assertFalse(json.loads(third.stdout)["stopped"])

    def test_draft_status_and_void_need_no_platform_session(self):
        from alpha_research.workflows.regular.batch_context import BatchContext
        from alpha_research.workflows.regular.batch_repository import BatchRepository
        from alpha_research.simulation.ports import CaseBinding
        with tempfile.TemporaryDirectory() as temp:
            batch = Path(temp) / "runs/GLB/D1/TOP3000/synthetic/20261028_120000_abcdef12"
            batch.mkdir(parents=True)
            BatchRepository(batch).capture_inputs(BatchContext(
                batch, "offline draft", "regular:batch:draft", "synthetic", "REGULAR",
                json.dumps({"region": "GLB", "delay": 1, "universe": "TOP3000"}),
                CaseBinding("draft", "draft"), "{}", "[]", (), "[]",
                "2026-10-28T04:00:00+00:00"))
            before = cli("--state-root", temp, "status")
            self.assertIn(str(batch), json.loads(before.stdout)["unfinished_batches"])
            voided = cli("--state-root", temp, "void", str(batch),
                         "--reason", "invalid model proposal")
            self.assertEqual(voided.returncode, 0, voided.stderr)
            after = cli("--state-root", temp, "status")
            self.assertEqual(json.loads(after.stdout)["unfinished_batches"], [])

    def test_knowledge_note_cli_records_and_lists_exact_notes(self):
        with tempfile.TemporaryDirectory() as temp:
            content = Path(temp) / "note.md"
            content.write_text("Exact ts_mean semantics.", encoding="utf-8")
            added = cli("--state-root", temp, "knowledge", "note", "put",
                        "--kind", "operator", "--key", "ts_mean",
                        "--content-file", str(content),
                        "--source", "operator handbook#ts_mean",
                        "--operator", "researcher")
            self.assertEqual(added.returncode, 0, added.stderr)
            listing = cli("--state-root", temp, "knowledge", "list",
                          "--kind", "operator")
            self.assertEqual(listing.returncode, 0, listing.stderr)
            notes = json.loads(listing.stdout)["operator_notes"]
            self.assertEqual(notes["ts_mean"]["content"], "Exact ts_mean semantics.")

    def test_remedy_cli_requires_review_before_verification(self):
        with tempfile.TemporaryDirectory() as temp:
            batch_dir = (Path(temp) / "runs" / "GLB" / "TOP300" / "1" /
                         "dataset-1" / "20261027_120000_abcd1234")
            batch_dir.mkdir(parents=True)
            prereg_path = batch_dir / "prereg.json"
            prereg_path.write_text(json.dumps({"objective": "CLI evidence fixture"}),
                                   encoding="utf-8")
            digest = hashlib.sha256(prereg_path.read_bytes()).hexdigest()
            (batch_dir / "state.json").write_text(json.dumps({
                "prereg_hashes": {str(prereg_path): digest},
            }), encoding="utf-8")
            (batch_dir / "simulation_intent.json").write_text(json.dumps({
                "status": "READ_BACK", "alpha_ids": ["alpha-1"],
            }), encoding="utf-8")
            readback = {"alpha-1": {
                "details": {"id": "alpha-1", "is": {"turnover": 0.25}},
                "checks": {"checks": []},
            }}
            gate = {"alpha-1": {"status": "FAIL", "metrics": {"turnover": 0.25}}}
            (batch_dir / "simulation_raw.json").write_text(json.dumps({
                "alpha_results": [{"alpha_id": "alpha-1"}],
            }), encoding="utf-8")
            (batch_dir / "gate.json").write_text(json.dumps(gate), encoding="utf-8")
            (batch_dir / "results.json").write_text(json.dumps({
                "readback": readback, "gate": gate,
            }), encoding="utf-8")
            remedy_file = Path(temp) / "remedy.json"
            remedy_file.write_text(json.dumps({
                "remedy_id": "R-CLI", "applies_to": ["S_TURNOVER_HI"],
                "preconditions": {}, "action": "smooth the field",
                "rationale": "reduce sparse jumps", "expected_effect": "lower turnover",
                "evidence": [{"batch": str(batch_dir), "alpha_id": "alpha-1",
                              "measured_change": "turnover 0.42 to 0.25"}],
            }), encoding="utf-8")
            added = cli("--state-root", temp, "knowledge", "remedy", "add",
                        "--file", str(remedy_file), "--operator", "researcher")
            self.assertEqual(added.returncode, 0, added.stderr)
            self.assertEqual(json.loads(added.stdout)["status"], "pending_review")
            reviewed = cli("--state-root", temp, "knowledge", "remedy", "review",
                           "--id", "R-CLI", "--status", "verified",
                           "--reviewer", "researcher", "--reason", "evidence checked")
            self.assertEqual(reviewed.returncode, 0, reviewed.stderr)
            self.assertEqual(json.loads(reviewed.stdout)["status"], "verified")


    def test_rebuild_pools_holds_single_writer_lock(self):
        sys.path.insert(0, str(ROOT))
        from alpha_research import cli as entry
        with tempfile.TemporaryDirectory() as temp:
            with patch("alpha_research.cli_commands.control_state.SingleWriterLock") as lock, \
                    redirect_stdout(StringIO()):
                result = entry.main(["--state-root", temp, "rebuild-pools"])
            self.assertEqual(result, 0)
            lock.assert_called_once_with(Path(temp) / "state" / "agent.lock")


if __name__ == "__main__":
    unittest.main()
