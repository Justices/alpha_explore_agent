"""Deep state paths preserve atomic evidence and recovery on Windows."""

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from alpha_research.state.filesystem import LocalFileSystem
from alpha_research.state.store import atomic_write_json, read_json
from alpha_research.state.store import StopSignals, update_stop_flag
from alpha_research.state.records import ResearchRecordStore
from alpha_research.agents.decisions import DecisionIdentity
from alpha_research.state.json_contract import read_strict_object
from alpha_research.state.writer_lock import SingleWriterLock
from alpha_research.integrations.model.journal import ModelCallJournal
from alpha_research.integrations.model.evidence import read_trusted_json
from alpha_research.integrations.brain.common import PlatformError
from alpha_research.integrations.brain.runtime.submission import SimulationSubmissionService
from alpha_research.integrations.brain.runtime.evidence import read_platform_json
from alpha_research.integrations.brain.runtime.ledger import SubmissionLedger
from alpha_research.simulation.budget import SimulationBudget
from alpha_research.simulation.repository import IntentRepository
from alpha_research.orchestration.evidence.trace_records import _evidence_manifest, _read_object
from alpha_research.application.operation_evidence import OperationEvidenceReader
from alpha_research.state.workspaces import WorkspaceBinding


class LongStatePathTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp()).resolve()
        self.assertTrue(self.root.is_relative_to(Path(tempfile.gettempdir()).resolve()))
        self.addCleanup(shutil.rmtree, LocalFileSystem.path(self.root))
        self.deep = self.root / ("case_" + "a" * 65) / ("review_" + "b" * 65) / ("evidence_" + "c" * 65)

    def test_atomic_json_and_lease_round_trip_beyond_windows_max_path(self):
        path = self.deep / ("d" * 64 + ".json")
        self.assertGreater(len(str(path)), 300)
        with SingleWriterLock(path.with_suffix(".lock")):
            atomic_write_json(path, {"reference": str(path), "revision": 1})
            self.assertTrue(SingleWriterLock.is_held(path.with_suffix(".lock")))
        value = read_strict_object(path, "deep evidence")
        self.assertEqual(value, read_json(path))
        self.assertEqual(value["reference"], str(path))
        self.assertFalse(value["reference"].startswith("\\\\?\\"))

    def test_model_evidence_copy_and_trusted_replay_keep_logical_references(self):
        source = self.root / "source.json"
        target = self.deep / ("e" * 32 + ".response.json")
        atomic_write_json(source, {"status": "ok", "value": "synthetic"})
        LocalFileSystem.path(target.parent).mkdir(parents=True)
        ModelCallJournal._copy_batch_evidence(source, target)
        self.assertEqual(read_trusted_json(target), json.loads(source.read_text()))
        self.assertFalse(list(LocalFileSystem.path(target.parent).glob(".tmp-*")))

    def test_unknown_post_marker_is_seen_before_any_new_submission(self):
        marker = self.deep / ("f" * 64 + ".post_started.json")
        atomic_write_json(marker, {"request_sha256": "a" * 64})
        service = SimulationSubmissionService(
            transport=None, workspace=None, identity=None, admission=None,
            history=None, collector=None, jobs=None, tags=None, capacity=None,
            shared_state=self.root, stop_signals=None, poll_timeout=0)
        with self.assertRaisesRegex(PlatformError, "do not repost"):
            service._post_prepared({}, {"post_started": marker}, {})
        self.assertEqual(read_platform_json(marker), {"request_sha256": "a" * 64})

    def test_intent_and_budget_cannot_be_recreated_after_unknown_submission(self):
        root = self.deep
        budget = SimulationBudget(root, owner="deep_case", limit=1)
        intents = IntentRepository(root)
        path = root / "run" / "simulation_intent.json"
        values = dict(workflow="regular", run_id="run", batch_id="batch",
                      settings={"region": "EUR"},
                      request={"variants": [{"expression": "rank(field)"}]})
        intent = intents.create(path, **values)
        budget.reserve(path, intent)
        intents.transition(path, expected_status="PREPARED", status="POSTING")
        intents.transition(path, expected_status="POSTING", status="OUTCOME_UNKNOWN")
        self.assertEqual(SimulationBudget(root, owner="deep_case").snapshot()["remaining"], 0)
        self.assertEqual(intents.load(path).status, "OUTCOME_UNKNOWN")
        with self.assertRaisesRegex(ValueError, "already exists"):
            intents.create(path, **values)

    def test_trace_manifest_reads_deep_evidence_without_rewriting_refs(self):
        path = self.deep / ("e" * 64 + ".json")
        value = {"batch_ref": str(self.deep)}
        atomic_write_json(path, value)
        self.assertEqual(_read_object(path, root=self.root), value)
        manifest = _evidence_manifest(self.root, {str(path)})
        self.assertEqual(manifest["status"], "COMPLETE")
        self.assertEqual(manifest["file_count"], 1)
        self.assertEqual(manifest["files"][0]["path"], str(path))

    def test_account_ledger_keeps_deep_unknown_post_occupied(self):
        state = self.deep / "state"
        path = (state / "platform" / "cases" / "case" / "sessions" / "run"
                / "batches" / "20261204_120000_abcdef12_production.post_started.json")
        marker = {"request_sha256": "b" * 64, "account_namespace": "account"}
        atomic_write_json(path, marker)
        self.assertEqual(list(SubmissionLedger(state).pending("account")), [(path, marker)])

    def test_deep_global_model_calls_retain_session_membership(self):
        journal = ModelCallJournal(self.deep)
        identity = DecisionIdentity.create(research_id="deep_case")
        call_id = "a" * 32
        record = {"call_id": call_id, "session_id": identity.session_id,
                  "research_id": identity.research_id}
        atomic_write_json(journal.call_paths(call_id)[2], record)
        calls = journal.calls_for(identity)
        self.assertEqual([row[0] for row in calls], [record])
        self.assertTrue(all(not str(ref).startswith("\\\\?\\") for ref in calls[0][1:]))

    def test_invalid_deep_candidate_must_be_reported_instead_of_silently_omitted(self):
        records = ResearchRecordStore(self.deep)
        atomic_write_json(records.path_for("candidate", "a" * 32), {"invalid": True})
        with self.assertRaises(ValueError):
            records.list("candidate")

    def test_rebound_deep_stop_flag_is_observed(self):
        signals = StopSignals(self.root)
        signals.global_flag = self.deep / "stopped" / ("stop_" + "c" * 64)
        update_stop_flag(signals.global_flag, True)
        self.assertTrue(signals.exists())

    def test_restart_discovers_deep_unsettled_simulation_and_model_calls(self):
        binding = WorkspaceBinding(self.deep, "a" * 32)
        reader = OperationEvidenceReader(binding, model_budget=None,
                                        evaluations=SimpleNamespace(references=lambda _: []))
        path = binding.root / "runs" / "batch" / "simulation_intent.json"
        reader.intents.create(path, workflow="regular", run_id="run", batch_id="batch",
                              settings={}, request={"variants": [{"expression": "rank(field)"}]})
        reader.intents.transition(path, expected_status="PREPARED", status="POSTING")
        model = binding.root / "state/logs/model_calls" / ("b" * 32 + ".record.json")
        atomic_write_json(model, {"research_id": "case", "status": "in_flight"})
        self.assertEqual(set(reader.discover("case")), {(path, "simulation"), (model, "model")})
        self.assertIsNone(reader.settlement(path, "simulation"))
        self.assertIsNone(reader.settlement(model, "model"))
