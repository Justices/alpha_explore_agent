"""Offline M3 contracts: publication, historical scope and advisory isolation."""
from pathlib import Path
from tests.portable_temp import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from alpha_research.application.feedback_evidence import ReviewedFeedbackEvidence
from alpha_research.application.native_research_knowledge import NativeResearchKnowledge
from alpha_research.application.research_knowledge import ResearchKnowledge
from alpha_research.knowledge.feedback_publication import FeedbackPublication
from alpha_research.knowledge.intelligence_contracts import KnowledgeKey, proposal
from alpha_research.knowledge.intelligence_repository import IntelligenceRepository
from alpha_research.knowledge.research_feedback import FeedbackProposalStore
from alpha_research.knowledge.research_hint_projection import project_research_hints
from alpha_research.simulation.ports import CaseBinding
from alpha_research.simulation.settled_evidence import settled_platform_evidence
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.store import atomic_write_json, file_sha256


SCOPE = {"region": "USA", "delay": 1, "universe": "TOP3000"}
ACCOUNT = "a" * 64
ORIGIN = "https://example.invalid"


class FeedbackClosureTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.repo = IntelligenceRepository(self.root / "knowledge")

    def native_record(self, value, *, note="reviewed"):
        digest = fingerprint_json(value)
        evidence = {"kind": "native_readback", "scope": SCOPE, "account_namespace": ACCOUNT,
                    "origin": ORIGIN, "sha256": "b" * 64, "retained": True,
                    "observed_at": "2026-01-01T00:00:00+00:00"}
        key = KnowledgeKey.from_evidence(evidence, "native_research_feedback", digest)
        return key, proposal(key, evidence, {"feedback": value, "review": {
            "decision": "ACCEPT_AS_ADVISORY", "proposal_sha256": digest, "note": note},
            "qualification_authority": False}, "explicit-feedback-review")

    def test_publication_failure_retries_same_prepared_record(self):
        value = {"kind": "native_research_feedback", "alpha_id": "A"}
        key, record = self.native_record(value)
        store = FeedbackProposalStore(self.root / "batch")
        digest = store.retain(value)
        publisher = Mock()
        publisher.publish.side_effect = [OSError("offline"), {"status": "PUBLISHED", "sha256": fingerprint_json(record)}]
        prepare = Mock(return_value=record)
        service = FeedbackPublication(publisher)
        args = dict(prepare=prepare, verify=lambda key, record: None, feedback=value, review_note="reviewed")
        self.assertEqual(service.accept(store, digest, **args)["status"], "RETRY_REQUIRED")
        self.assertEqual(store.list()["items"][0]["publication"]["status"], "RETRY_REQUIRED")
        self.assertEqual(store.list()["items"][0]["publication"]["review_note"], "reviewed")
        self.assertEqual(service.accept(store, digest, **args)["status"], "PUBLISHED")
        prepare.assert_called_once()
        self.assertEqual(publisher.publish.call_args_list[0], publisher.publish.call_args_list[1])
        with self.assertRaises(ValueError):
            service.accept(store, digest, **{**args, "review_note": "changed"})

    def test_rejected_feedback_never_publishes_and_deferral_is_archived(self):
        store = FeedbackProposalStore(self.root / "batch")
        publisher = Mock(wraps=self.repo)
        service = FeedbackPublication(publisher)
        value = {"kind": "native_research_feedback", "alpha_id": "A"}
        digest = store.retain(value)
        key, record = self.native_record(value)
        self.assertEqual(service.disposition(store, digest, decision="NEEDS_EVIDENCE",
            review_note="need context", feedback=value)["status"], "NEEDS_EVIDENCE")
        self.assertEqual(store.list()["items"][0]["publication"]["review_note"], "need context")
        publisher.publish.assert_not_called()
        args = dict(prepare=lambda: record, verify=lambda key, record: None, feedback=value, review_note="reviewed")
        self.assertEqual(service.accept(store, digest, **args)["status"], "PUBLISHED")
        self.assertEqual(len(list(store.root.glob("decision-*.json"))), 1)
        self.assertEqual(self.repo.latest(key)["status"], "AVAILABLE")
        other = {"kind": "native_research_feedback", "alpha_id": "B"}
        rejected = store.retain(other)
        result = service.disposition(store, rejected, decision="REJECTED", review_note="insufficient",
                                     feedback=other)
        self.assertEqual(result["status"], "REJECTED")
        self.assertEqual(service.disposition(store, rejected, decision="REJECTED",
            review_note="insufficient", feedback=other), result)
        with self.assertRaises(ValueError):
            service.accept(store, rejected, **{**args, "feedback": other})
        self.assertEqual(publisher.publish.call_count, 1)

    def test_native_history_scope_account_and_source_filters(self):
        value = {"kind": "native_research_feedback", "workflow": "optimization",
                 "source_alpha_id": "source-A", "definition": {"expression": "rank(a)"},
                 "metrics": {"sharpe": -0.1}, "limitations": ["IS only"]}
        key, record = self.native_record(value)
        self.assertIsNone(key.dataset_id)
        self.assertEqual(self.repo.publish(key, record, expected=None)["status"], "PUBLISHED")
        identity = {"account_namespace": ACCOUNT, "origin": ORIGIN}
        gateway = Mock()
        gateway.call.return_value = identity
        service = NativeResearchKnowledge(self.repo, gateway, lambda body: True)
        result = service.capture(scope=SCOPE, family="regular", source_alpha_id="source-A")
        self.assertEqual(result["items"][0]["metrics"]["sharpe"], -0.1)
        self.assertFalse(result["items"][0]["qualification_authority"])
        self.assertFalse(service.capture(scope=SCOPE, family="super")["items"])
        self.assertFalse(service.capture(scope=SCOPE, family="regular", source_alpha_id="other")["items"])
        self.assertFalse(service.capture(scope={**SCOPE, "universe": "TOP1000"}, family="regular")["items"])
        gateway.call.return_value = {**identity, "account_namespace": "c" * 64}
        self.assertFalse(service.capture(scope=SCOPE, family="regular")["items"])
        gateway.call.assert_called_with("research_knowledge_identity")

    def test_independent_research_cognition_receives_scope_only_history(self):
        from alpha_research.knowledge.cognition_hints import CognitionHints
        from alpha_research.knowledge.native_feedback_hints import NativeFeedbackHints
        value = {"kind": "native_research_feedback", "workflow": "super", "source_alpha_id": None,
                 "definition": {"selection": "1", "combo": "1"}, "metrics": {"sharpe": -0.1},
                 "limitations": ["IS only"]}
        key, record = self.native_record(value)
        self.repo.publish(key, record, expected=None)
        partition = {"rows": [], "snapshot_sha256": "d" * 64, "evidence": {
            "kind": "field_catalog", "scope": SCOPE, "dataset_id": "d1",
            "account_namespace": ACCOUNT, "origin": ORIGIN, "sha256": "d" * 64}}
        hints = CognitionHints(self.repo, self.repo, native_feedback=NativeFeedbackHints(self.repo, lambda _: True))
        result = hints.read(partition, "research_cognition")
        self.assertEqual(result["scope_history"]["items"][0]["workflow"], "super")
        self.assertFalse(result["scope_history"]["dataset_evidence"])
        self.assertNotIn("scope_history", hints.read(partition, "data_cognition"))

    def test_feedback_inbox_filters_completed_and_paginates_sources(self):
        from alpha_research.application.feedback_inbox import FeedbackInbox
        task_id = "1" * 32
        owner = SimpleNamespace(root=self.root, layout="isolated", owns=lambda p: p.is_relative_to(self.root))
        for name in ("a", "b"):
            (self.root / "runs" / "USA" / "D1" / "TOP3000" / "d1" / name / "execution" / "child" / "intelligence_feedback").mkdir(parents=True)
        tasks = SimpleNamespace(list=lambda: [{"task_id": task_id, "workflow": "regular"}], binding=lambda _: owner)
        regular = Mock()
        regular.inspect.side_effect = [
            {"items": [{"publication": {"status": "PENDING_REVIEW"}}, {"publication": {"status": "PUBLISHED"}}],
             "retry": {}, "next_cursor": None},
            {"items": [], "retry": {"readback": {"status": "RETRY_REQUIRED"}}, "next_cursor": None}]
        inbox = FeedbackInbox(tasks, regular, Mock())
        first = inbox.list(limit=1)
        self.assertEqual(len(first["items"][0]["items"]), 1)
        second = inbox.list(limit=1, cursor=first["next_cursor"])
        self.assertEqual(second["items"][0]["retry"]["readback"]["status"], "RETRY_REQUIRED")
        self.assertNotEqual(first["items"][0]["batch_ref"], second["items"][0]["batch_ref"])

    def test_embedded_optimization_inbox_dispatches_native_review(self):
        from alpha_research.application.feedback_inbox import FeedbackInbox
        task_id = "1" * 32
        owner = SimpleNamespace(root=self.root, layout="isolated", owns=lambda p: p.is_relative_to(self.root))
        path = self.root / "state/research_v1_1/optimization" / ("a" * 32 + "_simulation_intent.json")
        atomic_write_json(path, {})
        tasks = SimpleNamespace(list=lambda: [{"task_id": task_id, "workflow": "regular"}], binding=lambda _: owner)
        regular, native = Mock(), Mock()
        native.inspect.return_value = {"items": [{"publication": {"status": "PENDING_REVIEW"}}], "retry": {}, "next_cursor": None}
        result = FeedbackInbox(tasks, regular, native).list()
        self.assertEqual(result["items"][0]["workflow"], "optimization")
        self.assertEqual(result["items"][0]["task_workflow"], "regular")
        regular.inspect.assert_not_called()
        native.inspect.assert_called_once()

    def test_research_knowledge_missing_or_mismatched_catalog_is_optional(self):
        gateway = Mock()
        service = ResearchKnowledge(self.repo, gateway)
        args = dict(scope=SCOPE, dataset_id="d1", binding=CaseBinding("case", "run"), fields=[{"id": "a"}])
        gateway.call.return_value = {"status": "NOT_FOUND"}
        self.assertEqual(service.capture(**args)["status"], "NOT_FOUND")
        gateway.call.return_value = {"status": "AVAILABLE", "scope": SCOPE, "rows": [{"id": "a", "type": "VECTOR"}],
                                     "evidence": {"dataset_id": "d1"}}
        self.assertEqual(service.capture(**args)["reason"], "FIELD_DEFINITION_MISMATCH")
        gateway.call.side_effect = RuntimeError("offline")
        self.assertEqual(service.capture(**args)["status"], "UNAVAILABLE")
        gateway.call.assert_called_with("get_pinned_field_evidence", **SCOPE, dataset_id="d1", case_key="case", run_id="run")

    def test_project_hints_does_not_widen_field_pool(self):
        hints = {"items": [{"kind": "dataset_taxonomy", "groups": [{"member_ids": ["a", "b"]}]},
                           {"kind": "research_direction", "field_roles": [{"candidate_fields": ["b"]}]},
                           {"kind": "research_feedback", "field_ids": ["a", "b"]}]}
        result = project_research_hints(hints, {"a"})
        self.assertEqual(result["items"], [{"kind": "dataset_taxonomy", "groups": [{"member_ids": ["a"]}]}])
        self.assertEqual(hints["items"][0]["groups"][0]["member_ids"], ["a", "b"])

    def test_native_qualification_projection_rejects_mismatched_revision(self):
        from alpha_research.workflows.native_qualification_feedback import qualification_projection
        candidate_path, preferred_path = self.root / "candidate.json", self.root / "preferred.json"
        identity = {"workflow": "super", "alpha_id": "A", "candidate_id": "C", "candidate_ref": "run",
                    "policy_sha256": "b" * 64, "evidence_sha256": "c" * 64, "source_ref": "audit",
                    "failures": [], "pending": [], "updated_at": "2026-01-01T00:00:00+00:00"}
        refs = {"simulation_intent": "intent", "readback": "receipt"}
        candidate = {**identity, "status": "CANDIDATE", "preferred_status": "NOT_PREFERRED",
                     "gate_evidence": {"status": "CANDIDATE", "failures": [], "pending": [],
                                       "ra_fail_count": 0, "correlation_allowed": True}, "evidence_refs": refs}
        preferred = {**identity, "status": "NOT_PREFERRED",
                     "evidence_refs": {**refs, "candidate_record": str(candidate_path)}}
        atomic_write_json(candidate_path, candidate)
        atomic_write_json(preferred_path, preferred)
        from alpha_research.state.store import read_json
        runs = SimpleNamespace(evidence_path=Path, read_evidence=lambda path: read_json(path))
        execution = SimpleNamespace(status="candidate_evaluated", candidate_id="C", candidate_status="CANDIDATE",
            preferred_status="NOT_PREFERRED", policy_sha256="b" * 64, candidate_record_ref=str(candidate_path),
            preferred_record_ref=str(preferred_path))
        aggregate = SimpleNamespace(execution=execution, run_id="run")
        kwargs = dict(workflow="super", alpha_id="A", intent_ref="intent", readback_ref="receipt")
        result, evidence = qualification_projection(runs, aggregate, **kwargs)
        self.assertFalse(result["qualification_authority"])
        self.assertEqual(result["ra_fail_count"], 0)
        self.assertEqual(evidence["candidate_record_sha256"], file_sha256(candidate_path))
        atomic_write_json(preferred_path, {**preferred, "evidence_sha256": "d" * 64})
        with self.assertRaises(ValueError):
            qualification_projection(runs, aggregate, **kwargs)

    def test_platform_ledger_and_consumption_reject_modified_evidence(self):
        owner = SimpleNamespace(root=self.root, layout="isolated", owns=lambda path: path.is_relative_to(self.root))
        tasks = SimpleNamespace(load=lambda task: {}, binding=lambda task: owner)
        batch = "20261214_010203_1234abcd"
        output = self.root / "state/platform/cases/case/sessions/run/batches" / (batch + "_production.json")
        paths = {name: output.with_suffix(suffix) for name, suffix in {
            "marker": ".post_started.json", "progress": ".progress.json", "request": ".request.json",
            "admission": ".admission.json"}.items()}
        rows = [{"alpha_id": "A"}]
        atomic_write_json(output, rows)
        atomic_write_json(paths["request"], {"case_key": "case", "run_id": "run", "batch_id": batch, "label": "production"})
        atomic_write_json(paths["admission"], {"settings": SCOPE})
        digests = {"request_sha256": file_sha256(paths["request"]), "receipt_sha256": file_sha256(paths["admission"])}
        atomic_write_json(paths["marker"], {**digests, "task_id": "task", "account_namespace": ACCOUNT})
        atomic_write_json(paths["progress"], {**digests, "status": "COMPLETE", "output_sha256": file_sha256(output)})
        args = dict(task_id="task", account_namespace=ACCOUNT, binding=CaseBinding("case", "run"), batch_id=batch, label="production", rows=rows)
        verified = settled_platform_evidence(self.root, **args)
        with self.assertRaises(ValueError):
            settled_platform_evidence(self.root, **{**args, "account_namespace": "c" * 64})
        value = {"source": {"receipt_ref": str(output), "receipt_sha256": file_sha256(output)}}
        body = {"review": {"task_id": "task", "proposal_sha256": fingerprint_json(value)},
                "feedback": value, "platform_source": verified["source_refs"]}
        reader = ReviewedFeedbackEvidence(tasks)
        self.assertTrue(reader.verify(body))
        atomic_write_json(output, [{"alpha_id": "B"}])
        self.assertFalse(reader.verify(body))
        with self.assertRaises(ValueError):
            settled_platform_evidence(self.root, **args)
