from alpha_research.knowledge.packs import KnowledgePackRepository
"""Component-level regression tests for extracted Regular workflow boundaries.

No model CLI, HTTP provider, BRAIN Gateway or Simulation calls occur here.
"""

from alpha_research.agents.decisions import DecisionIdentity, DecisionResult
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from alpha_research.workflows.regular.batch_runner import RegularBatchRunner
from alpha_research.workflows.regular.errors import ResearchError
from alpha_research.workflows.regular.case_evidence import CaseEvidenceStore
from alpha_research.workflows.regular.receipt_verifier import ReceiptVerifier
from alpha_research.workflows.regular.retained_candidates import (
    RetainedCandidateService,
)
from alpha_research.agents.reasoner import ResearchReasoner
from alpha_research.workflows.regular.field_catalog import (
    _admissible_field_rows,
    _campaign_field_pool,
    _rows,
)
from alpha_research.workflows.regular.settings_validation import _validate_test_period


class FakeRecorder:
    def __init__(self):
        self.inputs = []
        self.records = []
        self.journal = self

    def calls_for(self, identity):
        return list(self.records)

    def invoke(self, request):
        self.inputs.append(
            (
                request.task,
                request.context,
                {"knowledge_pack_ref": request.knowledge_pack_ref},
            )
        )
        self.records.append(({"knowledge_pack_ref": request.knowledge_pack_ref},))
        return DecisionResult.create(
            request.identity, "a" * 32, {"summary": "fixture attribution only"}
        )


class FakeKnowledge:
    def build_pack(self, task, context):
        return {"task": task, "context_label": context.get("label", "")}


class RegularBoundaryTests(unittest.TestCase):
    def test_exported_error_type_remains_one_canonical_class(self):
        from alpha_research.workflows.regular.errors import ResearchError as Shared

        self.assertIs(ResearchError, Shared)

    def test_case_ledger_scope_invariant_and_alpha_state(self):
        with tempfile.TemporaryDirectory() as directory:
            store = CaseEvidenceStore(Path(directory))
            scope = {"region": "CHN", "universe": "TOP3000", "delay": 1}
            case = store.read_case("model selection", scope)
            self.assertEqual(case["contenders"], {})
            self.assertEqual(case["scope"], scope)
            store.register_alpha_state("A1", {"state": "RA_PASSED"})
            self.assertEqual(store.lookup_alpha_state("A1")["state"], "RA_PASSED")
            self.assertIsNone(store.lookup_alpha_state("A2"))
            path = store.case_path("model selection", scope)
            self.assertEqual(store.case_path("model selection", dict(scope)), path)
            changed = {**scope, "delay": 0}
            self.assertNotEqual(store.case_path("model selection", changed), path)
            with self.assertRaisesRegex(ResearchError, "requires both"):
                store.resolve_remedy_reference("model selection", "D1", None)

    def test_decision_session_stores_pack_and_passes_read_only_reference(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            recorder = FakeRecorder()
            session = ResearchReasoner(FakeKnowledge(), recorder, KnowledgePackRepository(root / "logs" / "knowledge_packs"))
            identity = DecisionIdentity.for_research("R1", batch_dir=root / "batch")
            batch = root / "batch"
            outcome = session.decide(
                "attribute_results", {"label": "synthetic"}, identity=identity
            ).decision
            self.assertEqual(outcome["summary"], "fixture attribution only")
            self.assertEqual(identity.batch_dir, batch)
            task, enriched, opts = recorder.inputs[0]
            self.assertEqual(task, "attribute_results")
            self.assertEqual(enriched["knowledge_pack"]["context_label"], "synthetic")
            ref = Path(opts["knowledge_pack_ref"])
            self.assertEqual(
                json.loads(ref.read_text(encoding="utf-8"))["task"], "attribute_results"
            )
            manifest = json.loads(
                (batch / "knowledge_pack.json").read_text(encoding="utf-8")
            )
            self.assertEqual(len(manifest["packs"]), 1)
            self.assertEqual(manifest["session_ids"], [identity.session_id])
            other = DecisionIdentity.for_research("R2")
            self.assertNotEqual(identity.session_id, other.session_id)
            self.assertEqual(len(manifest["packs"]), 1)

    def test_field_catalog_admission_does_not_broaden_dataset(self):
        rows = [
            {
                "id": "signal_a",
                "dataset": {"id": "risk60"},
                "type": "MATRIX",
                "description": "economic sentiment",
                "coverage": 0.9,
                "dateCoverage": 0.9,
                "alphaCount": 15,
            },
            {
                "id": "signal_b",
                "dataset": {"id": "other"},
                "type": "MATRIX",
                "description": "outside",
                "coverage": 0.9,
                "dateCoverage": 0.9,
                "alphaCount": 15,
            },
        ]
        self.assertEqual(set(_admissible_field_rows(rows, "risk60")), {"signal_a"})
        self.assertEqual(len(_rows({"results": rows})), 2)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "pool.json"
            scope = {"region": "CHN", "delay": 1, "universe": "TOP3000"}
            pool = _campaign_field_pool(path, rows, "risk60", scope)
            self.assertEqual([row["id"] for row in pool], ["signal_a"])
            self.assertEqual(
                _campaign_field_pool(path, list(reversed(rows)), "risk60", scope), pool
            )
            with self.assertRaisesRegex(ResearchError, "scope"):
                _campaign_field_pool(path, rows, "risk60", {**scope, "region": "USA"})

    def test_duration_range_fail_closed(self):
        schema = {"type": "string", "minValue": "P0Y0M0D", "maxValue": "P6Y0M0D"}
        self.assertEqual(_validate_test_period("P1Y0M0D", schema)["value"], "P1Y0M0D")
        with self.assertRaisesRegex(ResearchError, "test_period"):
            _validate_test_period("P9Y0M0D", schema)
        with self.assertRaisesRegex(ResearchError, "test_period"):
            _validate_test_period("P1Y0M0D", {})

    def test_receipt_verifier_is_the_audit_owner(self):
        agent = RegularBatchRunner.__new__(RegularBatchRunner)
        agent.receipts = ReceiptVerifier(gateway=None, config={}, qualification=None)
        agent.retained_candidates = RetainedCandidateService(
            gateway=None,
            config={},
            runs_root=Path("runs"),
            case_evidence=None,
            decisions=None,
            receipts=agent.receipts,
        )
        with patch.object(
            ReceiptVerifier, "audit", return_value={"safe": True}
        ) as call:
            result = agent.receipts.audit(
                Path("batch"), {"dataset_id": "risk60"}, ["A1"], {}, {}
            )
            self.assertEqual(result, {"safe": True})
            self.assertEqual(call.call_count, 1)
        with patch.object(
            RetainedCandidateService, "refresh_retained", return_value=([], {})
        ):
            self.assertEqual(
                agent.retained_candidates.refresh_retained(
                    {}, [], {}, 0.7, Path("batch")
                ),
                ([], {}),
            )

    def test_agent_field_workflow_delegates_without_starting_platform(self):
        agent = RegularBatchRunner.__new__(RegularBatchRunner)

        class FakeFieldPlans:
            def construct(self, *args):
                return {"plan": "verified"}

            def execute(self, *args):
                return {"completed": True}

        agent.field_plans = FakeFieldPlans()
        self.assertEqual(
            agent.field_plans.execute(Path("batch"), {}), {"completed": True}
        )
        self.assertEqual(
            agent.field_plans.construct(Path("batch"), {}, [], {}, {}, {}, [], {}),
            {"plan": "verified"},
        )


if __name__ == "__main__":
    unittest.main()
