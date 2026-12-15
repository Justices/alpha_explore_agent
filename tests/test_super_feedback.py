from alpha_research.knowledge.history import ResearchHistoryReader
from alpha_research.qualification.diagnostics import ResearchDiagnostics
from alpha_research.knowledge.common import KnowledgeError
"""Regression tests for scope-bound Super research feedback."""
import unittest



class FakeRecordStore:
    def __init__(self, rows):
        self.rows = rows

    def list(self, kind):
        if kind != "super_run":
            raise AssertionError("unexpected record kind")
        return list(self.rows)


class SuperFeedbackTests(unittest.TestCase):
    def test_feedback_is_bounded_to_exact_region_and_objective(self):
        rows = [{
            "run_id": f"run-{index}", "region": "USA",
            "objective": "quality alpha", "status": "candidate_evaluated",
            "candidate_alpha_id": f"ALPHA-{index}",
            "candidate_status": "CANDIDATE",
            "preferred_status": "NOT_PREFERRED",
            "audit_ref": f"audit-{index}", "readback_ref": f"readback-{index}",
            "updated_at": f"2026-11-{index + 1:02d}T00:00:00+00:00",
        } for index in range(7)]
        rows.extend([
            {**rows[-1], "run_id": "other-region", "region": "CHN"},
            {**rows[-1], "run_id": "other-objective", "objective": "other"},
        ])
        rows.append({**rows[-1], "run_id": "current",
                     "updated_at": "2026-11-30T00:00:00+00:00"})
        feedback = ResearchHistoryReader(FakeRecordStore(rows), diagnostics=ResearchDiagnostics()).super_findings("USA", "quality alpha",
            exclude_run_id="current", limit=3)
        self.assertEqual([row["run_id"] for row in feedback],
                         ["run-6", "run-5", "run-4"])
        self.assertNotIn("other-region", repr(feedback))
        self.assertNotIn("other-objective", repr(feedback))

    def test_feedback_limit_must_be_positive(self):
        with self.assertRaises(KnowledgeError):
            ResearchHistoryReader(FakeRecordStore([]), diagnostics=ResearchDiagnostics()).super_findings("USA", "quality alpha", limit=0)


if __name__ == "__main__":
    unittest.main()
