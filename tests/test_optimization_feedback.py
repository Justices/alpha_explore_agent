from alpha_research.knowledge.history import ResearchHistoryReader
from alpha_research.qualification.diagnostics import ResearchDiagnostics
from alpha_research.knowledge.common import KnowledgeError
"""Regression tests for source-bound optimization feedback."""
import unittest



class FakeRecordStore:
    def __init__(self, rows):
        self.rows = rows

    def list(self, kind):
        if kind != "candidate_branch":
            raise AssertionError("unexpected record kind")
        return list(self.rows)


class OptimizationFeedbackTests(unittest.TestCase):
    def test_review_preserves_distinct_failure_modes_inside_performance_category(self):
        class Store:
            def list(self, kind):
                return [{"branch_id": str(i), "source_alpha_id": "A", "source_properties_sha256": "a" * 64,
                         "candidate_id": str(i), "created_at": str(i)} for i in range(8)]
            def get(self, kind, key):
                return {"candidate_ref": key, "workflow": "optimization",
                        "failures": ["turnover" if key == "0" else "fitness"]}
        report = ResearchHistoryReader(Store(), diagnostics=ResearchDiagnostics()).optimization_review(
            {"alpha_id": "A", "source_properties_sha256": "a" * 64}, baseline_details={}, effective_settings={})
        self.assertIn("0", [item["branch_id"] for item in report["findings"]])

    def test_review_keeps_old_failure_mechanisms_and_descriptive_metric_changes(self):
        class Store:
            def list(self, kind):
                return [{"branch_id": f"B{i}", "source_alpha_id": "A",
                         "source_properties_sha256": "a" * 64,
                         "candidate_id": f"C{i}", "candidate_alpha_id": f"R{i}",
                         "candidate_status": "METRICS_FAILED" if i else "CORR_REJECTED",
                         "effective_settings": {"region": "USA", "delay": 1},
                         "changes": ["longer window"], "created_at": str(i),
                         "candidate_definition_sha256": str(i)} for i in range(8)]

            def get(self, kind, key):
                i = int(key[1:])
                return {"workflow": "optimization", "candidate_ref": f"B{i}",
                        "alpha_id": f"R{i}",
                        "status": "METRICS_FAILED" if i else "CORR_REJECTED",
                        "failures": ["fitness"] if i else ["prod_correlation"], "pending": [],
                        "metrics": {"sharpe": 1.8, "fitness": 0.9, "margin": 0.0006}}

        reader = ResearchHistoryReader(Store(), diagnostics=ResearchDiagnostics())
        self.assertTrue(callable(getattr(reader, "optimization_review", None)))
        report = reader.optimization_review(
            {"alpha_id": "A", "source_properties_sha256": "a" * 64},
            baseline_details={"is": {"sharpe": 1.5, "fitness": 0.8, "margin": 0.0005}},
            effective_settings={"region": "USA", "delay": 1}, limit=4)
        self.assertEqual(report["attempt_count"], 8)
        self.assertEqual(len(report["findings"]), 4)
        self.assertIn("B0", [row["branch_id"] for row in report["findings"]])
        latest = report["findings"][0]
        self.assertAlmostEqual(latest["comparison"]["metric_deltas"]["sharpe"], 0.3)
        self.assertTrue(latest["comparison"]["descriptive_only"])
        self.assertEqual(len(report["definition_digests"]), 8)

    def test_review_refuses_foreign_candidate_evidence(self):
        class Store:
            def list(self, kind):
                return [{"branch_id": "B", "source_alpha_id": "A",
                         "source_properties_sha256": "a" * 64, "candidate_id": "C"}]
            def get(self, kind, key):
                return {"workflow": "optimization", "candidate_ref": "FOREIGN",
                        "metrics": {"sharpe": 99}}
        reader = ResearchHistoryReader(Store(), diagnostics=ResearchDiagnostics())
        self.assertTrue(callable(getattr(reader, "optimization_review", None)))
        report = reader.optimization_review(
            {"alpha_id": "A", "source_properties_sha256": "a" * 64},
            baseline_details={}, effective_settings={})
        self.assertEqual(report["findings"][0]["metrics"], {})
        self.assertEqual(report["findings"][0]["evidence_state"], "unresolved")

    def test_only_same_immutable_source_and_bounded_latest_branches_are_returned(self):
        rows = []
        for index in range(7):
            rows.append({
                "branch_id": f"branch-{index}",
                "source_alpha_id": "ALPHA-1",
                "source_properties_sha256": "a" * 64,
                "objective": f"objective-{index}",
                "rationale": f"rationale-{index}",
                "changes": [f"change-{index}"],
                "status": "awaiting_independent_authorization",
                "receipt_ref": None,
                "audit_ref": None,
                "created_at": f"2026-11-{index + 1:02d}T00:00:00+00:00",
                "updated_at": f"2026-11-{index + 1:02d}T00:00:00+00:00",
            })
        rows.append({
            **rows[-1], "branch_id": "different-definition",
            "source_properties_sha256": "b" * 64,
            "objective": "must not leak",
        })
        rows.append({
            **rows[-1], "branch_id": "different-alpha",
            "source_alpha_id": "ALPHA-2",
            "source_properties_sha256": "a" * 64,
        })
        findings = ResearchHistoryReader(FakeRecordStore(rows), diagnostics=ResearchDiagnostics()).optimization_findings({
                "alpha_id": "ALPHA-1",
                "source_properties_sha256": "a" * 64,
            }, limit=3)
        self.assertEqual([row["branch_id"] for row in findings],
                         ["branch-6", "branch-5", "branch-4"])
        self.assertNotIn("must not leak", repr(findings))

    def test_feedback_requires_verified_source_identity(self):
        with self.assertRaises(KnowledgeError):
            ResearchHistoryReader(FakeRecordStore([]), diagnostics=ResearchDiagnostics()).optimization_findings({
                "alpha_id": "ALPHA-1",
            })


if __name__ == "__main__":
    unittest.main()
