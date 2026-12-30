"""Regression contracts for semantic analysis."""


from tests.catalog_case import FIELDS
from tests.profile_case import ProfileCase


class SemanticAnalysisTests(ProfileCase):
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

    def test_managed_semantic_cache_binds_field_notes_rules_and_model_route(self):
        self.preview()
        with self.assertRaises(ValueError):
            self.accept(lead="unknown")
        self.assertFalse(self.invocations)

    def test_fresh_batch_reuses_exact_dataset_and_completed_packet_from_partial_batch(self):
        self.execute()
        self.fields.append(dict(self.fields[0], id="unseen", description=""))
        self.refresh(FIELDS)
        report = self.execute(seed=False)
        self.assertEqual(report["model_calls"], 0)
        self.assertEqual(report["processed"], 3)

    def test_dataset_cache_does_not_override_an_open_checkpoint(self):
        self.preview()
        self.activate()
        first = self.build()
        self.assertEqual(self.build()["plan_sha256"], first["plan_sha256"])
        self.assertEqual(len(self.invocations), 1)

    def test_stable_semantics_reuses_when_only_screening_statistics_change(self):
        self.reuse(lambda fields: fields[0].update(coverage=0.9))

    def test_stop_resumes_the_original_plan_once(self):
        self.stopped()
        report = self.build()
        self.assertEqual(report["plan_sha256"], self.auth["plan_sha256"])
        self.assertEqual(report["processed"], 2)
        self.assertEqual(len(self.invocations), 1)

    def test_exact_identity_reordering_needs_no_extra_call(self):
        self.reuse(lambda fields: fields.reverse())

    def test_missing_source_stops_before_model(self):
        self.fields[0].pop("description")
        report = self.execute()
        self.assertEqual(report["unknown"], 2)
        self.assertFalse(self.invocations)
