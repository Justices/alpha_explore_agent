"""Recorded model usage never acts as a cumulative execution quota."""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from alpha_research.agents.governance import ModelBudgetError, ModelCallLedger


class ModelUsageObservationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        # This is the historical sealed shape, including the obsolete flag.
        self.policy = {"max_calls": 80, "max_reported_tokens": 20,
                       "enforce_reported_token_limit": True, "failover": "manual"}
        self.ledger = ModelCallLedger(self.root, self.policy)
        self.path, _ = self.ledger._paths("original-campaign")
        self.original_calls = [
            {"call_id": f"call-{i}", "task": "construct_field_expressions", "status": "OK",
             "role": None, "backend": None, "backend_sha256": None,
             "token_in": 10000, "token_out": 2000}
            for i in range(80)
        ]
        self.ledger._write(self.path, {
            "schema_version": 1, "research_id": "original-campaign",
            "policy": self.policy, "policy_sha256": self.ledger.policy_sha256,
            "calls": deepcopy(self.original_calls),
        })

    def test_original_80_successful_calls_can_resume_without_rewriting_history(self):
        before = self.path.read_bytes()
        status = self.ledger.status("original-campaign")
        self.assertFalse(status["blocked"])
        self.assertEqual(status["attempts"], 80)
        self.assertEqual(status["reported_tokens"], 960000)
        self.assertEqual(status["call_usage_mode"], "observe")
        self.assertEqual(status["token_usage_mode"], "observe")
        self.assertIsNone(status["model_call_limit"])
        self.assertIsNone(status["reported_token_limit"])
        self.assertEqual(self.path.read_bytes(), before)
        restarted = ModelCallLedger(self.root, self.policy)
        restarted.reserve("original-campaign", "call-81", task="select_scope")
        restarted.settle("original-campaign", "call-81", success=True, token_in=20, token_out=5)
        state = restarted.read("original-campaign")
        self.assertEqual(state["calls"][:80], self.original_calls)
        self.assertEqual(state["policy"], self.policy)
        status = restarted.status("original-campaign")
        self.assertEqual((status["attempts"], status["successful"], status["reported_tokens"]), (81, 81, 960025))
        self.assertFalse(status["blocked"])

    def test_unknown_attempt_still_requires_reconciliation(self):
        self.ledger.reserve("original-campaign", "new-call", task="select_scope")
        self.assertTrue(self.ledger.status("original-campaign")["blocked"])
        with self.assertRaises(ModelBudgetError):
            self.ledger.reserve("original-campaign", "duplicate", task="select_scope")

    def test_invalid_evidence_is_not_treated_as_an_empty_counter(self):
        row = json.loads(self.path.read_text(encoding="utf-8"))
        row["calls"] = []
        self.path.write_text(json.dumps(row), encoding="utf-8")
        with self.assertRaises(ModelBudgetError):
            self.ledger.reserve("original-campaign", "new-call", task="select_scope")


if __name__ == "__main__":
    unittest.main()
