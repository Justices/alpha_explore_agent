"""Regression contracts for semantic analysis."""

from uuid import uuid4

from alpha_research.agents.model_contracts import ModelError
from alpha_research.workflows.regular import semantic_field_plan as packets
from alpha_research.workflows.regular.errors import FieldPacketModelError, ResearchError
from alpha_research.workflows.regular.semantic_contracts import (
    validated_semantic_fields,
)
from tests.catalog_case import FIELDS
from tests.postgresql_instance import checkpoint_evidence
from tests.profile_case import ProfileCase, decision


class SemanticAnalysisTests(ProfileCase):
    def test_independent_fields_reuse_across_reordered_and_changed_pool(self):
        data = self.inputs()
        before = self.dependency(data)
        data["fields"].reverse()
        data["fields"][0]["description"] = "other field"
        self.assertEqual(self.dependency(data), before)

    def test_independent_field_cache_binds_dataset_analysis_and_account(self):
        data = self.inputs()
        base = self.dependency(data)
        self.assertNotEqual(base, self.dependency(data, dataset={"interpretation": "new"}))
        self.assertNotEqual(base, self.dependency(data, account="other"))

    def test_same_source_reuses_cached_members_on_repeated_build(self):
        self.assertEqual(self.execute()["model_calls"], 1)
        self.preview(seed=False)
        self.activate()
        report = self.build()
        self.assertEqual(report["model_calls"], 0)
        self.assertEqual(report["processed"], 2)
        self.assertEqual(report["unknown"], 1)
        self.assertEqual(self.build()["processed"], 2)
        self.assertEqual(len(self.invocations), 1)
        closed = self.writer.close(self.running, self.lease, receipt=self.receipt(self.running))
        self.assertEqual(closed["status"], "completed")

    def test_independent_cache_invalidates_only_changed_field_diagnostics(self):
        data = self.inputs()
        data["field_diagnostics"] = [{"field_id": "f0", "coverage": 1}]
        keys = [self.dependency(data, f) for f in ("f0", "f1")]
        data["field_diagnostics"][0]["coverage"] = 0
        self.assertNotEqual(keys[0], self.dependency(data))
        self.assertEqual(keys[1], self.dependency(data, "f1"))

    def test_managed_semantic_cache_binds_field_notes_rules_and_model_route(self):
        self.preview()
        with self.assertRaises(ValueError):
            self.accept(lead="unknown")
        self.assertFalse(self.invocations)

    def test_independent_policy_does_not_reuse_legacy_packet_as_fields(self):
        with self.assertRaises(ResearchError):
            packets._check_cached({"contract": "semantic_exact_packet_v1"}, self.namespace, {}, "f0")
        self.assertEqual(self.execute()["model_calls"], 1)

    def test_field_packets_respect_ten_field_boundary_and_cache_hits(self):
        for size in (1, 9, 10, 11, 12, 16, 21, 100):
            with self.subTest(fields=size):
                self.packing(size)

    def test_fresh_batch_reuses_exact_dataset_and_completed_packet_from_partial_batch(self):
        self.execute()
        self.fields.append(dict(self.fields[0], id="unseen", description=""))
        self.refresh(FIELDS)
        report = self.execute(seed=False)
        self.assertEqual(report["model_calls"], 0)
        self.assertEqual(report["processed"], 3)

    def test_dataset_cache_rejects_wrong_account_or_tampered_payload(self):
        self.reject_pin(account_id=uuid4())
        with self.assertRaises(ResearchError):
            packets._check_cached(
                dict(contract=packets.CACHE_CONTRACT, account_namespace=self.namespace),
                self.namespace,
                {},
                "f0",
            )

    def test_dataset_cache_does_not_override_an_open_checkpoint(self):
        self.preview()
        self.activate()
        first = self.build()
        self.assertEqual(self.build()["plan_sha256"], first["plan_sha256"])
        self.assertEqual(len(self.invocations), 1)

    def test_stable_semantics_reuses_when_only_screening_statistics_change(self):
        data = self.inputs()
        before = self.dependency(data)
        data["fields"][0].update(coverage=0.3, userCount=11)
        self.assertEqual(before, self.dependency(data))
        self.reuse(lambda fields: fields[0].update(coverage=0.9))

    def test_stop_resumes_the_original_plan_once(self):
        self.stopped()
        report = self.build()
        self.assertEqual(report["plan_sha256"], self.auth["plan_sha256"])
        self.assertEqual(report["processed"], 2)
        self.assertEqual(len(self.invocations), 1)

    def test_unknown_is_explicit_and_forged_metadata_rejected(self):
        data = self.inputs(2)
        answer = decision("analyze_field_semantics", data).decision["fields"]
        self.assertIsNone(answer[0]["attributes"]["publication_lag"])
        answer[0]["attributes"]["unit"]["value"] = "invented"
        with self.assertRaises(ResearchError):
            validated_semantic_fields(answer, data["fields"])

    def test_exact_identity_reordering_needs_no_extra_call(self):
        self.reuse(lambda fields: fields.reverse())

    def test_invalid_field_evidence_repairs_only_original_packet(self):
        data = self.inputs(2)
        answer = decision("analyze_field_semantics", data).decision["fields"]
        with self.assertRaises(ResearchError):
            validated_semantic_fields(answer[:1], data["fields"])
        validated_semantic_fields(answer, data["fields"])
        self.assertEqual([row["field_id"] for row in answer], ["f0", "f1"])

    def test_exhausted_repair_preserves_accepted_prefix(self):
        saved = []

        def analyze(i):
            if i == 2:
                raise ModelError("exhausted")
            return str(i)

        with self.assertRaises(FieldPacketModelError):
            packets.run_field_packets(
                analyze,
                lambda i, value: saved.append(value),
                0,
                4,
                parallel=False,
                dataset="demo",
                workflow="regular",
                stopped=lambda: False,
            )
        self.assertEqual(checkpoint_evidence(prefix=saved)["prefix"], ["0", "1"])

    def test_missing_source_stops_before_model(self):
        self.fields[0].pop("description")
        report = self.execute()
        self.assertEqual(report["unknown"], 2)
        self.assertFalse(self.invocations)
