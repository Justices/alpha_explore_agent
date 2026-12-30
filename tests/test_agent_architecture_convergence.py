"""Offline contract tests for the production workflow boundary and optional knowledge."""

from contextlib import nullcontext
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from alpha_research.application.research_proposals import regular_proposal
from alpha_research.application.research_worker import ResearchWorker, research_run_type
from alpha_research.application.native_research_run import NativeResearchRun
from alpha_research.application.prestudy_research_run import PrestudyResearchRun
from alpha_research.application.regular_research_run import RegularResearchRun
from alpha_research.application.research_knowledge import ResearchKnowledge
from alpha_research.application.simulation_execution import SimulationSubmission
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.state.fingerprint import fingerprint_json


SCOPE = {"region": "USA", "delay": 1, "universe": "TOP"}
FIELDS = [{"id": "z", "type": "MATRIX"}, {"id": "other", "type": "MATRIX"}]
SOURCE = {"kind": "field_catalog", "dataset_id": "demo", "scope": SCOPE,
          "retained": True, "sha256": "a" * 64, "account_namespace": "b" * 64, "origin": "https://example.invalid"}
PROFILES = {"z": {"evidence": SOURCE, "body": {"evaluation": "PROPOSED"}}}


class KnowledgeCaptureTests(TestCase):
    def test_capture_only_same_pool_and_published_assets(self):
        repository = Mock()
        repository.verified.return_value = FIELDS
        repository.directions.return_value = {"items": [
            {"status": "AVAILABLE", "direction_id": "rev", "sha256": "c" * 64,
             "direction": {"mechanism": "Hypothesis", "field_roles": [
                 {"role": "signal", "information_type": "revision", "candidate_fields": ["z", "other"]}]}},
            {"status": "STALE", "direction_id": "old"}],
            "next_cursor": None, "unavailable_records": 0}
        repository.research_assets.side_effect = [
            {"items": [{"status": "AVAILABLE", "id": "m", "sha256": "d" * 64, "asset": {
                "name": "Research method", "purpose": "test", "preconditions": "known",
                "limitations": "inferred"}}], "next_cursor": None, "unavailable_records": 0},
            {"items": [{"status": "AVAILABLE", "id": "s", "sha256": "e" * 64, "asset": {
                "direction_id": "rev", "field_ids": ["other"], "construction": "test",
                "falsification": "test", "limitations": "inferred"}}], "next_cursor": None, "unavailable_records": 0}]
        result = ResearchKnowledge(repository).capture_profiles(
            scope=SCOPE, dataset_id="demo", fields=FIELDS[:1], profiles=PROFILES)
        self.assertEqual(result["status"], "PARTIAL")
        self.assertTrue(result["advisory_only"])
        self.assertIn("knowledge_refs", result["reference_format"])
        self.assertEqual([x["kind"] for x in result["items"]], ["research_direction", "research_method"])
        self.assertEqual(result["items"][0]["field_roles"][0]["candidate_fields"], ["z"])
        repository.verified.assert_called_once_with(SOURCE)
        repository.latest.assert_not_called()

    def test_missing_profile_changed_scope_and_changed_definition_do_not_gate(self):
        repository = Mock()
        repository.verified.return_value = [{"id": "z", "type": "VECTOR"}]
        service = ResearchKnowledge(repository)
        for profiles, scope, reason in (
            ({}, SCOPE, "NO_CONSUMED_FIELD_PROFILE"),
            (PROFILES, {**SCOPE, "universe": "OTHER"}, "PROFILE_SCOPE_MISMATCH"),
            (PROFILES, SCOPE, "FIELD_DEFINITION_MISMATCH"),
        ):
            with self.subTest(reason=reason):
                result = service.capture_profiles(scope=scope, dataset_id="demo", fields=FIELDS[:1], profiles=profiles)
                self.assertEqual(result["reason"], reason)
                self.assertEqual(result["items"], [])
        repository.directions.assert_not_called()
        repository.verified.side_effect = RuntimeError("database unavailable")
        self.assertEqual(service.capture_profiles(scope=SCOPE, dataset_id="demo", fields=FIELDS[:1],
                                                  profiles=PROFILES)["status"], "UNAVAILABLE")


class WorkflowTests(TestCase):
    def test_workflow_dispatch_and_shared_execution(self):
        expected = {"case": RegularResearchRun, "batch": RegularResearchRun, "campaign": RegularResearchRun,
                    "super": NativeResearchRun, "optimization": NativeResearchRun, "field_prestudy": PrestudyResearchRun}
        for mode, cls in expected.items():
            self.assertIs(research_run_type(mode), cls)
            self.assertFalse(hasattr(cls, "submit_new"))
            self.assertFalse(hasattr(cls, "collect"))
        with self.assertRaisesRegex(TaskStorageError, "UNSUPPORTED_RESEARCH_MODE"):
            research_run_type("unknown")

    def test_intent_recovery_does_not_resend_unknown(self):
        reader, groups = Mock(), Mock()
        reader.batches.return_value = {"rows": [{"batch_id": "x", "status": "running", "groups": ["a", "b"]}]}
        groups.read.side_effect = [
            {"intent_id": "a", "attempt_status": "PROVEN_UNSENT", "attempt_id": "a1"},
            {"intent_id": "b", "attempt_status": "UNKNOWN", "attempt_id": "b1"}]
        worker = ResearchWorker(None, reader, None, self.fail, lambda *_: nullcontext((None, groups, None, None)),
                                self.fail, qualify=self.fail, account_namespace=self.fail, knowledge=self.fail,
                                delivery=lambda _: Mock())
        worker.run(SimpleNamespace(task_id="task", research_id="r"),
                   dict(command="intent", mode="campaign", workflow="regular", configuration={}, target="b"))
        reader.batches.return_value = {"rows": []}
        with self.assertRaisesRegex(TaskStorageError, "RECOVERY_TARGET_CHANGED"):
            worker.run(SimpleNamespace(task_id="task", research_id="r"),
                       dict(command="intent", mode="campaign", workflow="regular", configuration={}, target="missing"))
        groups.submit.assert_not_called()
        groups.reconcile.assert_called_once_with("r", "b")
        groups.publish.assert_not_called()

    def test_attribution_only_needs_no_simulation_or_new_model_for_settled_batches(self):
        reader = Mock()
        reader.batches.return_value = {"rows": [{"status": "completed", "attribution": "complete"}]}
        groups = SimpleNamespace(read=self.fail)
        calls = SimpleNamespace(recorded=self.fail, evaluate=self.fail)
        worker = ResearchWorker(None, reader, None, self.fail, lambda *_: nullcontext((None, groups, calls, None)),
                                self.fail, qualify=self.fail, account_namespace=self.fail, knowledge=self.fail,
                                delivery=lambda _: Mock())
        worker.run(SimpleNamespace(task_id="task", research_id="r"),
                   dict(command="attribution", mode="campaign", workflow="regular", configuration={},
                        request={"objective": "test"}, business_research_id="regular:test"))
        reader.batches.assert_called_once_with("task", offset=0, limit=100)

    def test_seed_recovery_does_not_recapture_knowledge(self):
        capture = Mock(return_value={"status": "AVAILABLE", "items": [{"kind": "research_method", "id": "m"}],
                                     "source_sha256": fingerprint_json(SOURCE), "advisory_only": True})
        run = RegularResearchRun(SimpleNamespace(research_id="r", task_id="task"),
                                 {"request": {"objective": "test"}, "business_research_id": "regular:test",
                                  "mode": "campaign", "command": "start", "slots": 1}, {},
                                 catalog=Mock(), schedule=Mock(), results=Mock(), assess=self.fail,
                                 check_stop=lambda: False, knowledge=capture, evaluate=self.fail,
                                 submission=SimulationSubmission(Mock(), check_stop=lambda: False, collect=self.fail))
        run.complete_batch = Mock()
        batch = {"batch_id": "b", "dataset_id": "demo", "case_id": "case", "pool_id": "p", "groups": [],
                 "research_id": "r", "combination_id": "one", **SCOPE}
        facts = {"pool_id": "p", "settings_id": "s", "operators_id": "o",
                 "dataset_id": "demo", "fields": FIELDS[:1]}
        run.results.context.return_value = facts
        run.schedule.generation.return_value = {}
        seed = None
        frozen = []

        def generation_progress(*args, **kwargs):
            nonlocal seed
            if kwargs.get("offset") == -1:
                self.assertNotIn("evidence", kwargs["checkpoint"])
                frozen.append(kwargs["checkpoint"])
                seed = dict(kwargs["checkpoint"], evidence=PROFILES)
                return seed
            if kwargs.get("offset") == 0:
                return kwargs["checkpoint"]
            return {"input": seed, "segments": []}
        run.schedule.generation_progress.side_effect = generation_progress
        with patch("alpha_research.application.regular_generation.regular_settings", return_value={}), \
                patch("alpha_research.application.regular_generation.regular_proposal", return_value=([], [])) as proposal:
            run.execute_plan(batch, 2)
            run.complete_batch.assert_called_once_with(batch, [])
            self.assertEqual(seed["knowledge_contract"], "regular_advisory_v1")
            self.assertEqual(proposal.call_args.kwargs["knowledge"], capture.return_value)
            run.execute_plan(batch, 1)
            self.assertEqual(proposal.call_args.kwargs["remaining"], 2)
            self.assertEqual(proposal.call_args.kwargs["knowledge"], seed["knowledge"])
            for changed in ({}, {"z": {"evidence": {**SOURCE, "sha256": "d" * 64}}}):
                seed["evidence"] = changed
                run.execute_plan(batch, 2)
                self.assertEqual(proposal.call_args.kwargs["knowledge"]["items"], [])
                self.assertEqual(proposal.call_args.kwargs["knowledge"]["reason"], "PROFILE_SOURCE_MISMATCH")
            with self.assertRaisesRegex(TaskStorageError, "GENERATION_INPUTS_CHANGED"):
                run.execute_plan({**batch, "case_id": "wrong-case"}, 2)
            seed.pop("knowledge_contract")
            seed.pop("knowledge")
            seed.pop("prior_batch")
            with self.assertRaisesRegex(TaskStorageError, "GENERATION_INPUTS_CHANGED"):
                run.execute_plan(batch, 2)
            capture.assert_called_once()
            self.assertEqual(len(frozen), 1)

    def test_new_context_separates_inference_and_probes_and_filters_packet(self):
        decisions = Mock()
        decisions.decide.return_value = SimpleNamespace(decision={"variants": [], "reason": "no signal"})
        facts = {"dataset_id": "demo", "ppa": False, "operators": []}
        profiles = {**PROFILES, "other": {"evidence": SOURCE}}
        knowledge = {"status": "AVAILABLE", "items": [
            {"kind": "signal_pattern", "field_ids": ["other"]},
            {"kind": "research_method", "id": "m"}], "advisory_only": True}
        regular_proposal(decisions, {"objective": "test"}, facts, {}, fields=FIELDS[:1],
                         evidence=profiles, remaining=1, knowledge=knowledge, prior={"observations": []})
        context = decisions.decide.call_args.args[1]
        self.assertEqual(context["probe_results"], {})
        self.assertEqual(context["field_profiles"], PROFILES)
        self.assertEqual(context["research_knowledge"]["items"], [knowledge["items"][1]])
        regular_proposal(decisions, {"objective": "test"}, facts, {}, fields=FIELDS[:1],
                         evidence=profiles, remaining=1, prior={"observations": []},
                         knowledge={"status": "NOT_FOUND", "items": [], "advisory_only": True})
        context = decisions.decide.call_args.args[1]
        self.assertEqual(context["probe_results"], {})
        self.assertEqual(context["field_profiles"], PROFILES)
        self.assertEqual(context["research_knowledge"]["items"], [])
