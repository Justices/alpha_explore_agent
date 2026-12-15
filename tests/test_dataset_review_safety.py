"""Dataset review cannot manufacture a model-selected simulation or replay an intent."""

from alpha_research.agents.decisions import DecisionResult
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from alpha_research.state.store import atomic_write_json
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.knowledge.distillation import ResearchLogDistiller
from alpha_research.qualification.diagnostics import ResearchDiagnostics
from alpha_research.workflows.regular.dataset_review import (
    DatasetReviewError,
    DatasetReviewService,
)


class Agent:
    def __init__(self, root, selection=None):
        self.runs_root = root / "runs"
        self.runs_root.mkdir(exist_ok=True)
        self.config = {"scope": {"region": "GLB"}}
        self.model = object()
        self.stop_flag = None
        self.selection = selection
        self.calls = []
        self.attribution = self
        self.decisions = self
        self.review_service = DatasetReviewService(
            runs_root=self.runs_root,
            state_root=root,
            decisions=self.decisions,
            attribution=self.attribution,
            distiller=ResearchLogDistiller(ResearchDiagnostics()),
            execute_optimization=Mock(),
            recover_optimization=Mock(),
        )

    def decide(self, task, context, *, identity):
        self.calls.append(("decide", task))
        assert task == "review_dataset_results"
        assert context["dataset_id"] == "risk60"
        return DecisionResult.create(
            identity,
            "a" * 32,
            {
                "summary": "Measured baseline permits controlled hypothesis testing",
                "selection": self.selection,
                "selection_reason": "The observed turnover suggests testing smoothing",
            },
        )

    def attribute_saved_batch(self, batch, result):
        raise AssertionError("verified completed attribution must be reused")


def setup_case(root, selection=None):
    agent = Agent(root, selection)
    batch = root / "runs" / "GLB" / "D1" / "TOP3000" / "risk60" / "batch-1"
    batch.mkdir(parents=True)
    settings = {
        "region": "GLB",
        "delay": 1,
        "universe": "TOP3000",
        "instrument_type": "EQUITY",
    }
    atomic_write_json(
        batch / "prereg.json",
        {
            "dataset_id": "risk60",
            "variants": [
                {"expression": "rank(signal_a)", "research": {"idea": "test"}}
            ],
            "simulation_settings": settings,
        },
    )
    atomic_write_json(
        batch / "simulation_intent.json",
        {
            "status": "READ_BACK",
            "alpha_ids": ["A1"],
            "settings": settings,
        },
    )
    atomic_write_json(
        batch / "results.json",
        {
            "alpha_ids": ["A1"],
            "attribution_status": "complete",
            "attribution": {"summary": "observed metrics were read back"},
            "readback": {"A1": {"details": {"is": {"sharpe": 1.5, "fitness": 0.9}}}},
            "gate": {"A1": {"status": "FAIL", "failures": ["fitness"]}},
        },
    )
    directory = (
        root
        / "state"
        / "research_v1_1"
        / "campaign_runs"
        / "dataset_reviews"
        / "CAMP"
        / "risk60"
    )
    receipt = {
        "batch_dir": str(batch),
        "dataset_id": "risk60",
        "alpha_ids": ["A1"],
        "attribution_status": "complete",
    }
    request = {
        "objective": "test alpha",
        "region": "GLB",
        "delay": 1,
        "universe": "TOP3000",
        "ppa_profile": False,
    }
    return agent, directory, receipt, request


class ReviewSafetyTests(unittest.TestCase):
    def test_comparison_context_compacts_nested_audit_and_keeps_evidence_reference(self):
        distiller = ResearchLogDistiller(ResearchDiagnostics())
        raw = "RAW_SENTINEL" * 5000
        observation = {"alpha_id": "A1", "evidence_ref": "saved/results.json",
                       "metrics": {"sharpe": 1.5}, "gate": {"status": "FAIL", "failures": ["fitness"],
                           "canonical_audit": {"local_gate": {"raw": raw}}},
                       "yearly_stats": [{"year": 2020, "sharpe": 1.0, "raw": raw}],
                       "correlations": {"raw": raw}}
        context = {"eligible_sources": [], "batch_attributions": [{
            "batch_ref": "saved/parent", "structure_comparisons": {"comparisons": [
                {"status": "measured", "reference": observation, "observed": observation,
                 "metric_deltas": {"sharpe": .2}}], "effectiveness_proven": False}}]}
        result = distiller.dataset_review_context(context)
        self.assertFalse("RAW_SENTINEL" in json.dumps(result), "comparison context must exclude raw audit payloads")
        observed = result["batch_attributions"][0]["structure_comparisons"]["comparisons"][0]["observed"]
        self.assertEqual(observed["evidence_ref"], "saved/results.json")
        self.assertEqual(observed["metrics"]["sharpe"], 1.5)
        self.assertTrue(observed["evidence_sha256"])
        self.assertTrue("RAW_SENTINEL" in json.dumps(context), "original evidence must remain unchanged")

    def test_dataset_review_keeps_component_comparison_lineage(self):
        import shutil
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            agent, directory, receipt, request = setup_case(root)
            original = Path(receipt["batch_dir"])
            parent = agent.runs_root / "structured_parent"
            child = parent / "execution" / "group1"
            shutil.copytree(original, child)
            prereg_path = child / "prereg.json"
            prereg = json.loads(prereg_path.read_text(encoding="utf-8"))
            design = {"relationship_id": "r", "stage": "mechanism", "parent_expression": "rank(reference)"}
            prereg["variants"][0]["comparison"] = design
            atomic_write_json(prereg_path, prereg)
            comparisons = {"effectiveness_proven": False, "comparisons": [{"status": "pending", "relationship_id": "r"}]}
            atomic_write_json(parent / "results.json", {"alpha_ids": ["A1"],
                "child_batches": [{"batch_dir": str(child), "alpha_ids": ["A1"]}],
                "structure_comparisons": comparisons, "structure_unresolved": ["control not yet measured"]})
            report, measured, pending = agent.review_service._batch_evidence("risk60", {**receipt, "batch_dir": str(parent)})
            self.assertIsNone(pending)
            self.assertEqual(report["structure_comparisons"], comparisons)
            self.assertEqual(measured["A1"]["comparison_design"], design)

    def test_new_review_compacts_audit_data_and_preserves_source_evidence(self):
        with tempfile.TemporaryDirectory() as td:
            agent, directory, receipt, request = setup_case(Path(td))
            result_path = Path(receipt["batch_dir"]) / "results.json"
            result = json.loads(result_path.read_text(encoding="utf-8"))
            gate = result["gate"]["A1"]
            gate.update(pending=["prod_correlation_unavailable"],
                        canonical_audit={"evidence_complete": False,
                            "gate_config": {"fitness_min": 1.0},
                            "local_gate": {"raw": "RAW_SENTINEL" * 5000}})
            atomic_write_json(result_path, result)
            before = result_path.read_bytes()
            captured = []
            original_decide = agent.decide

            def decide(task, context, *, identity):
                captured.append(context)
                return original_decide(task, context, identity=identity)

            with patch.object(agent, "decide", side_effect=decide):
                report = agent.review_service.review(
                    directory, request, "risk60", [receipt], [], allow_optimization=False)
            self.assertFalse("RAW_SENTINEL" in json.dumps(captured[0]), "raw audit must not enter model context")
            source = captured[0]["eligible_sources"][0]
            self.assertEqual(source["expression"], "rank(signal_a)")
            self.assertEqual(source["metrics"], {"sharpe": 1.5, "fitness": 0.9})
            self.assertEqual(source["gate"]["failures"], ["fitness"])
            self.assertEqual(source["gate"]["pending"], ["prod_correlation_unavailable"])
            self.assertEqual(source["gate"]["canonical_audit"]["gate_config"], {"fitness_min": 1.0})
            self.assertEqual(source["gate_evidence"]["source_ref"], str(result_path))
            self.assertEqual(source["gate_evidence"]["json_pointer"], "/gate/A1")
            self.assertEqual(source["gate_evidence"]["sha256"], fingerprint_json(gate))
            self.assertEqual(result_path.read_bytes(), before)
            self.assertEqual(report["model_context_version"], 2)
            self.assertEqual(captured[0]["model_context_version"], 2)
            agent.review_service.execute_optimization.assert_not_called()

    def test_legacy_pending_review_keeps_original_model_context(self):
        with tempfile.TemporaryDirectory() as td:
            agent, directory, receipt, request = setup_case(Path(td))
            result_path = Path(receipt["batch_dir"]) / "results.json"
            result = json.loads(result_path.read_text(encoding="utf-8"))
            result["gate"]["A1"]["canonical_audit"] = {"original_payload": "SAVED_CONTEXT"}
            atomic_write_json(result_path, result)
            atomic_write_json(directory / "review.json", {
                "schema_version": 1, "dataset_id": "risk60", "objective": request["objective"],
                "status": "attribution_pending", "attribution": None, "source": None,
                "optimization": None})
            with patch.object(agent, "decide", wraps=agent.decide) as decide:
                report = agent.review_service.review(
                    directory, request, "risk60", [receipt], [], allow_optimization=False)
            context = decide.call_args.args[1]
            self.assertNotIn("model_context_version", context)
            self.assertNotIn("model_context_version", report)
            self.assertEqual(context["eligible_sources"][0]["gate"], result["gate"]["A1"])

    def test_interrupted_compact_review_reuses_the_same_context(self):
        with tempfile.TemporaryDirectory() as td:
            agent, directory, receipt, request = setup_case(Path(td))
            first_context = []

            def interrupted(task, context, *, identity):
                first_context.append(context)
                raise RuntimeError("interrupted before model response")

            with patch.object(agent, "decide", side_effect=interrupted):
                with self.assertRaisesRegex(RuntimeError, "interrupted"):
                    agent.review_service.review(
                        directory, request, "risk60", [receipt], [], allow_optimization=False)
            saved = json.loads((directory / "review.json").read_text(encoding="utf-8"))
            self.assertEqual(saved["model_context_version"], 2)
            self.assertEqual(saved["status"], "attribution_pending")
            with patch.object(agent, "decide", wraps=agent.decide) as decide:
                report = agent.review_service.review(
                    directory, request, "risk60", [receipt], [], allow_optimization=False)
            self.assertEqual(decide.call_args.args[1], first_context[0])
            self.assertEqual(report["status"], "no_selection")
            agent.review_service.execute_optimization.assert_not_called()

    def test_unknown_review_context_version_blocks_before_model_call(self):
        with tempfile.TemporaryDirectory() as td:
            agent, directory, receipt, request = setup_case(Path(td))
            atomic_write_json(directory / "review.json", {
                "schema_version": 1, "dataset_id": "risk60", "objective": request["objective"],
                "status": "attribution_pending", "model_context_version": 99})
            with self.assertRaisesRegex(DatasetReviewError, "context version"):
                agent.review_service.review(directory, request, "risk60", [receipt], [])
            self.assertEqual(agent.calls, [])

    def test_saved_pilot_review_validates_selection_and_defers_optimization(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            agent, directory, receipt, request = setup_case(root, "A1")
            with patch.object(
                agent.review_service,
                "execute_optimization",
                side_effect=AssertionError("pilot cannot start another simulation"),
            ):
                report = agent.review_service.review(
                    directory,
                    request,
                    "risk60",
                    [receipt],
                    [],
                    allow_optimization=False,
                )
                again = agent.review_service.review(
                    directory,
                    request,
                    "risk60",
                    [receipt],
                    [],
                    allow_optimization=False,
                )
            self.assertEqual(report, again)
            self.assertEqual(report["status"], "optimization_deferred")
            self.assertEqual(report["source"]["alpha_id"], "A1")
            self.assertNotIn("optimization_intent_ref", report)

    def test_null_selection_is_idempotent_and_does_not_simulate(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            agent, directory, receipt, request = setup_case(root)
            with patch.object(
                agent.review_service,
                "execute_optimization",
                side_effect=AssertionError("must never optimize"),
            ):
                result = agent.review_service.review(
                    directory, request, "risk60", [receipt], []
                )
                again = agent.review_service.review(
                    directory, request, "risk60", [receipt], []
                )
            self.assertEqual(result["status"], "no_selection")
            self.assertEqual(again, result)
            self.assertEqual(
                [x for x in agent.calls if x[0] == "decide"],
                [("decide", "review_dataset_results")],
            )

    def test_unknown_alpha_selection_is_rejected_before_simulation(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            agent, directory, receipt, request = setup_case(root, "A999")
            with patch.object(
                agent.review_service,
                "execute_optimization",
                side_effect=AssertionError("must never optimize"),
            ):
                with self.assertRaisesRegex(DatasetReviewError, "measured source"):
                    agent.review_service.review(
                        directory, request, "risk60", [receipt], []
                    )
            self.assertEqual(
                json.loads((directory / "review.json").read_text())["status"],
                "attribution_pending",
            )

    def test_optimization_intent_resume_uses_exact_existing_target(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            agent, directory, receipt, request = setup_case(root, "A1")
            calls = []

            def uncertain(*, run_id, **kwargs):
                calls.append(("start", run_id))
                self.assertEqual(kwargs["alpha_id"], "A1")
                self.assertEqual(kwargs["expected_dataset"], "risk60")
                self.assertEqual(kwargs["expected_settings"]["universe"], "TOP3000")
                intent = (
                    root
                    / "state"
                    / "research_v1_1"
                    / "optimization"
                    / f"{run_id}_simulation_intent.json"
                )
                atomic_write_json(intent, {"status": "OUTCOME_UNKNOWN"})
                raise RuntimeError("response lost after submission")

            def settle(intent):
                calls.append(("recover", Path(intent).stem))
                self.assertTrue(Path(intent).is_file())
                return {
                    "candidate_alpha_id": "OPT1",
                    "candidate_status": "EVIDENCE_PENDING",
                }

            with (
                patch.object(
                    agent.review_service, "execute_optimization", side_effect=uncertain
                ) as optimize,
                patch.object(
                    agent.review_service, "recover_optimization", side_effect=settle
                ) as recover,
            ):
                first = agent.review_service.review(
                    directory, request, "risk60", [receipt], []
                )
                self.assertEqual(first["status"], "optimization_pending")
                second = agent.review_service.review(
                    directory, request, "risk60", [receipt], []
                )
                self.assertEqual(second["status"], "complete")
                self.assertEqual(second["optimization"]["candidate_alpha_id"], "OPT1")
                self.assertEqual(
                    agent.review_service.review(
                        directory, request, "risk60", [receipt], []
                    ),
                    second,
                )
                optimize.assert_called_once()
                recover.assert_called_once()
                self.assertEqual(len([x for x in agent.calls if x[0] == "decide"]), 1)

    def test_missing_optimization_intent_fails_closed_without_replaying(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            agent, directory, receipt, request = setup_case(root, "A1")
            with patch.object(
                agent.review_service,
                "execute_optimization",
                side_effect=RuntimeError("crashed before intent"),
            ) as execute:
                first = agent.review_service.review(
                    directory, request, "risk60", [receipt], []
                )
                self.assertEqual(first["status"], "optimization_pending")
                with self.assertRaisesRegex(DatasetReviewError, "intent is missing"):
                    agent.review_service.review(
                        directory, request, "risk60", [receipt], []
                    )
                execute.assert_called_once()

    def test_review_root_escape_is_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            agent, directory, receipt, request = setup_case(root)
            with self.assertRaisesRegex(DatasetReviewError, "directory"):
                agent.review_service.review(
                    root / "other", request, "risk60", [receipt], []
                )


if __name__ == "__main__":
    unittest.main()
