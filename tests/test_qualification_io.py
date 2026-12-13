"""Offline qualification I/O: bounded readers, immutable evidence, single gate owner."""
import json
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from threading import Event, get_ident
from unittest.mock import Mock, patch

from alpha_research.simulation.receipts import SimulationReadback
from alpha_research.simulation.ports import CaseBinding
from alpha_research.workflows.regular.batch_qualification import RegularBatchQualification
from alpha_research.workflows.regular.qualification_io import YearlyEvidence, QualificationPrefetch
from alpha_research.qualification.diagnostic_evidence import DiagnosticEvidenceReader


class QualificationIOTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        path = self.root / "simulation_readback.json"
        path.write_text('{"alpha_id":"A1"}', encoding="utf-8")
        self.receipt = SimulationReadback(json.dumps([{"alpha_id": "A1"}]), path)
        self.source = YearlyEvidence.binding(self.root, self.receipt)
        self.rows = {"A1": {"records": [[2024, 0.2]]}}

    def test_evidence_is_bound_to_exact_child_receipt_and_alpha_ids(self):
        record = YearlyEvidence.capture(self.source, self.rows)
        self.assertEqual(record.match(self.root, self.receipt), self.rows)
        self.assertIsNone(record.match(self.root / "other", self.receipt))
        different = SimulationReadback(json.dumps([{"alpha_id": "A2"}]), self.receipt.receipt_ref)
        self.assertIsNone(record.match(self.root, different))
        self.assertIsNone(replace(record, captured_at=time.monotonic() - 61).match(self.root, self.receipt))
        self.receipt.receipt_ref.write_text("changed", encoding="utf-8")
        self.assertIsNone(record.match(self.root, self.receipt))
        with self.assertRaises(ValueError):
            YearlyEvidence.capture(self.source, {"A2": []})

    def test_optional_unresolved_statistics_do_not_replace_fresh_read(self):
        record = YearlyEvidence.capture(self.source, {"A1": {"status": "unresolved"}})
        self.assertEqual(record.match(self.root, self.receipt), {})

    def test_offer_is_nonblocking_bounded_and_independent_of_research_owner(self):
        entered, release = Event(), Event()
        owners = []
        record = YearlyEvidence.capture(self.source, self.rows)

        def read(child):
            owners.append(get_ident())
            entered.set()
            if not release.wait(5):
                raise RuntimeError("fixture timeout")
            return record

        io = QualificationPrefetch(read, capacity=2)
        try:
            self.assertTrue(io.offer(self.root))
            self.assertTrue(entered.wait(5))
            self.assertFalse(io.ready(self.root))
            # The reader is blocked, but simulation dispatch can offer more
            # work and return immediately, even when the bounded inventory fills.
            self.assertFalse(io.offer(self.root))
            self.assertTrue(io.offer(self.root / "second"))
            self.assertFalse(io.offer(self.root / "third"))
            self.assertNotIn(get_ident(), owners)
        finally:
            release.set()
            io.close()
        self.assertTrue(io.ready(self.root))
        self.assertEqual(io.take(self.root), record)
        self.assertIsNone(io.take(self.root))
        self.assertFalse(io.offer(self.root / "after-close"))

    def test_pending_prefetch_does_not_block_packet_or_reorder_case_commits(self):
        from alpha_research.workflows.regular.field_pipeline.recovery import FieldGroupRecovery
        entered, release = Event(), Event()
        def read(child):
            entered.set()
            if not release.wait(5):
                raise RuntimeError("fixture timeout")
            return YearlyEvidence.capture(self.source, self.rows)
        io = QualificationPrefetch(read, capacity=2)
        repository = Mock()
        first, second = self.root / "1", self.root / "2"
        repository.child.side_effect = lambda number: self.root / str(number)
        dispatcher = Mock(deferred=True, qualification_io=io)
        dispatcher.stopped.return_value = False
        dispatcher.ready_readbacks.return_value = {first, second}
        dispatcher.budget_skipped.return_value = set()
        recovery = FieldGroupRecovery(repository=repository, dispatcher=dispatcher,
                                      recovery=Mock(), case_evidence=Mock(), batches=Mock())
        entries = [{"group": 1}, {"group": 2}]
        try:
            self.assertTrue(io.offer(first))
            self.assertTrue(entered.wait(5))
            with patch.object(recovery, "_qualify_child", return_value={"alpha_ids": []}) as qualify:
                recovery.qualify_ready_prefix(entries)
                qualify.assert_not_called()
                release.set()
                io.close()
                recovery.qualify_ready_prefix(entries)
                self.assertEqual([call.args[1] for call in qualify.call_args_list], [first, second])
                recovery.qualify_ready_prefix(entries)
                self.assertEqual(qualify.call_count, 2)
        finally:
            release.set()
            io.close()

    def test_failed_optional_worker_does_not_poison_siblings(self):
        record = YearlyEvidence.capture(self.source, self.rows)
        def read(child):
            if child.name == "failed":
                raise OSError("fixture read error")
            return record
        io = QualificationPrefetch(read, capacity=2)
        try:
            self.assertTrue(io.offer(self.root / "failed"))
            self.assertTrue(io.offer(self.root / "healthy"))
            self.assertIsNone(io.take(self.root / "failed"))
            self.assertEqual(io.take(self.root / "healthy"), record)
        finally:
            io.close()

    def test_prefetch_port_never_reads_ra_or_correlation_or_mutates_case(self):
        gateway, cases, decisions, retained, receipts = (Mock() for _ in range(5))
        gateway.call.return_value = self.rows["A1"]
        qualification = RegularBatchQualification(
            gateway=gateway, config={}, case_evidence=cases, decisions=decisions,
            retained_candidates=retained, receipts=receipts,
            diagnostic_evidence=DiagnosticEvidenceReader())
        with patch("alpha_research.workflows.regular.batch_qualification.BatchRepository") as repo:
            repo.return_value.platform_binding.return_value = CaseBinding("case", "run")
            self.assertEqual(qualification.collect_yearly_evidence(self.root, ["A1"]), self.rows)
        gateway.call.assert_called_once_with("get_alpha_yearly_stats", alpha_id="A1",
                                             case_key="case", run_id="run")
        for collaborator in (cases, decisions, retained, receipts):
            self.assertEqual(collaborator.mock_calls, [])

    def test_only_explicit_read_failure_is_deferrable_before_case_writes(self):
        from alpha_research.integrations.brain.gateway import GatewayError
        from alpha_research.workflows.regular.errors import QualificationReadPending, ResearchError
        gateway, cases, decisions, retained, receipts = (Mock() for _ in range(5))
        qualification = RegularBatchQualification(
            gateway=gateway, config={}, case_evidence=cases, decisions=decisions,
            retained_candidates=retained, receipts=receipts,
            diagnostic_evidence=DiagnosticEvidenceReader())
        with patch("alpha_research.workflows.regular.batch_qualification.BatchRepository") as repo:
            repo.return_value.platform_binding.return_value = CaseBinding("case", "run")
            args = dict(batch_dir=self.root, prereg={}, alpha_ids=["A1"],
                        simulation_settings={}, execution_context=None)
            gateway.call.side_effect = GatewayError("unavailable", code="NETWORK_READ_UNAVAILABLE")
            with self.assertRaises(QualificationReadPending):
                qualification.qualify(**args)
            gateway.call.side_effect = GatewayError("unavailable", code="CONNECTION_UNAVAILABLE")
            with self.assertRaises(GatewayError):
                qualification.qualify(**args)
            gateway.call.side_effect = None
            gateway.call.return_value = {"id": "wrong"}
            with self.assertRaisesRegex(ResearchError, "ID mismatch"):
                qualification.qualify(**args)
        for collaborator in (cases, decisions, retained, receipts):
            self.assertEqual(collaborator.mock_calls, [])

    def test_real_completion_reuses_verified_yearly_but_still_fetches_fresh_ra(self):
        from alpha_research.application.regular_composition import build_regular_batch_runner
        from alpha_research.config import default_config
        from alpha_research.orchestration.execution.regular_rehearsal import (
            RegularRehearsalGateway, RegularRehearsalModel,
        )
        from alpha_research.state.records import offline_mock_record_scope
        from alpha_research.state.store import read_json
        from alpha_research.workflows.regular.batch_context import BatchSpec

        root = self.root / "actual"
        gateway = RegularRehearsalGateway(root, region="USA", dataset_ids=["synthetic"],
                                          category="OTHER")
        config = default_config()
        config["scope"].update(region="USA", delay=1)
        agent = build_regular_batch_runner(gateway, RegularRehearsalModel(),
                                           config, root / "runs")
        service = agent.recovery.completion
        complete = service.complete
        prefetched = []
        def finish(batch_dir, *args, **kwargs):
            before = len(gateway.calls)
            evidence = agent.recovery.prefetch_qualification(batch_dir)
            self.assertIsInstance(evidence, YearlyEvidence)
            self.assertEqual(gateway.calls[before:], ["get_alpha_yearly_stats"])
            before = len(gateway.calls)
            result = complete(batch_dir, *args, **kwargs, prefetched_yearly=evidence)
            self.assertIn("get_alpha_details", gateway.calls[before:])
            self.assertNotIn("get_alpha_yearly_stats", gateway.calls[before:])
            prefetched.append(evidence)
            return result

        with (offline_mock_record_scope(),
              patch.object(service, "complete", side_effect=finish)):
            result = agent.execute(BatchSpec("synthetic qualification I/O", dataset_id="synthetic",
                                             field_research=True))
        self.assertEqual(len(prefetched), 1)
        self.assertEqual(len(result["alpha_ids"]), 1)
        child = Path(result["child_batches"][0]["batch_dir"])
        saved = read_json(child / "results.json")
        alpha_id = result["alpha_ids"][0]
        self.assertEqual(saved["readback"][alpha_id]["yearly_stats"]["count"], 6)
        self.assertGreater(saved["gate"][alpha_id]["ra_fail_count"], 0)
        self.assertNotIn("check_correlation", gateway.calls)
        self.assertNotIn("submit_alpha", gateway.calls)
        self.assertIsNone(agent.recovery.prefetch_qualification(child))

    def test_disabled_reader_does_not_start_workers(self):
        io = QualificationPrefetch(None, capacity=2)
        self.assertFalse(io.offer(self.root))
        self.assertIsNone(io.take(self.root))
        io.close()
        self.assertIsNone(io._executor)


if __name__ == "__main__":
    unittest.main()
