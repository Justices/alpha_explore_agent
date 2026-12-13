"""Offline semantic profile packet, source and cache tests."""
import copy
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from alpha_research.state.store import read_json, atomic_write_json
from alpha_research.workflows.regular.errors import (
    ResearchError, BatchRecoveryRequired, SemanticDecisionRejected,
)
from alpha_research.workflows.regular.semantic_analysis import (
    DATASET_ATTRIBUTES, FIELD_ATTRIBUTES, prepare_semantics, load_semantics, semantic_inputs,
    validate_record,
)


def context(batch, count=10):
    # Match BatchContext.__post_init__: macOS tempfile paths may traverse
    # /var -> /private/var before entering the trusted research directory.
    batch = Path(batch).resolve()
    return SimpleNamespace(batch_dir=batch, dataset_id="analyst", research_id=batch.name,
        scope={"region": "USA", "delay": 1, "universe": "TOP3000"},
        dataset_selection={"description": "Analyst earnings forecasts and revisions"},
        fields=[{"id": f"f{i}", "type": "MATRIX", "description": f"Earnings forecast {i}",
                 "units": "USD"} for i in range(count)])


def decision(task, request, **kwargs):
    if task == "analyze_dataset_semantics":
        response = {"dataset": {"description_excerpt": "Analyst earnings forecasts",
                    "interpretation": "Expected earnings", "uncertainties": ["Publication lag unknown"],
                    "attributes": {key: None for key in DATASET_ATTRIBUTES}}}
    else:
        response = {"fields": [{"field_id": row["id"], "description_excerpt": row["description"],
                     "semantic_role": "expectation", "signal_use": "signal",
                     "interpretation": "Forecast level", "uncertainties": ["Horizon unknown"],
                     "attributes": {**dict.fromkeys(FIELD_ATTRIBUTES),
                                    "unit": {"value": row["units"], "source_key": "units"}}}
                    for row in request["fields"]]}
    return SimpleNamespace(decision=response, call_id=task + str(request.get("round_index", 0)),
                           identity=SimpleNamespace(session_id="test-session"))


class SemanticAnalysisTests(unittest.TestCase):
    def independent_context(self, path, count=10):
        from alpha_research.workflows.regular.semantic_field_plan import POLICY
        ctx = context(path, count)
        ctx.semantic_request_policy = POLICY
        ctx.memory_account_namespace = "a" * 64
        return ctx

    def test_independent_fields_reuse_across_reordered_and_changed_pool(self):
        with tempfile.TemporaryDirectory() as directory:
            first = self.independent_context(Path(directory) / "a")
            model = Mock()
            model.decide.side_effect = decision
            prepare_semantics(first, model, None)
            self.assertEqual(model.decide.call_count, 3)
            second = self.independent_context(Path(directory) / "b")
            second.fields.reverse()
            second.fields[3]["description"] = "Changed forecast"
            second.fields[6]["units"] = "EUR"
            model.reset_mock()
            profile, digest = prepare_semantics(second, model, None)
            self.assertEqual([call.args[0] for call in model.decide.call_args_list],
                             ["analyze_dataset_semantics", "analyze_field_semantics"])
            self.assertEqual(model.decide.call_args.args[1]["target_field_ids"], ["f6", "f3"])
            self.assertEqual([row["field_id"] for row in profile["fields"]],
                             [row["id"] for row in second.fields])
            self.assertEqual(load_semantics(second, digest), profile)
            record = read_json(second.batch_dir / "dataset_semantic_profile.json")
            self.assertEqual(sum(e["kind"] == "cached" for e in record["field_plan"]["entries"]), 8)
            self.assertEqual(record["analysis_calls"][1]["field_cache_origin"], first.research_id)
            record["field_plan"]["entries"][0]["evidence"]["row"]["interpretation"] = "changed"
            from alpha_research.state.fingerprint import fingerprint_json
            record["field_plan_sha256"] = fingerprint_json(record["field_plan"])
            with self.assertRaises(ResearchError):
                validate_record(record, semantic_inputs(second), complete=True)

    def test_independent_dynamic_packets_resume_frozen_requests(self):
        from alpha_research.workflows.regular.semantic_field_plan import TARGET_BYTES
        from alpha_research.state.fingerprint import canonical_json_bytes
        with tempfile.TemporaryDirectory() as directory:
            first = self.independent_context(Path(directory) / "a", count=5)
            for field in first.fields:
                field["description"] += "x" * 6000
            model = Mock()
            model.decide.side_effect = decision
            with self.assertRaises(ResearchError):
                prepare_semantics(first, model, None, stopped=lambda: model.decide.call_count >= 2)
            saved = read_json(first.batch_dir / "dataset_semantic_profile.json")
            plan = saved["field_plan"]
            self.assertEqual([e["field_ids"] for e in plan["entries"]],
                             [["f0", "f1"], ["f2", "f3"], ["f4"]])
            # Another batch fills shared cache, but cannot change this batch's frozen calls.
            second = self.independent_context(Path(directory) / "b", count=5)
            second.fields = copy.deepcopy(first.fields)
            model.reset_mock()
            prepare_semantics(second, model, None)
            model.reset_mock()
            profile, digest = prepare_semantics(first, model, None)
            self.assertEqual([call.args[1]["target_field_ids"] for call in model.decide.call_args_list],
                             [["f2", "f3"], ["f4"]])
            for call in model.decide.call_args_list:
                self.assertLessEqual(len(canonical_json_bytes(call.args[1])), TARGET_BYTES)
            self.assertEqual(load_semantics(first, digest), profile)
            self.assertEqual(read_json(first.batch_dir / "dataset_semantic_profile.json")["field_plan"], plan)

    def test_independent_field_cache_binds_dataset_analysis_and_account(self):
        with tempfile.TemporaryDirectory() as directory:
            first = self.independent_context(Path(directory) / "a", count=3)
            model = Mock()
            model.decide.side_effect = decision
            prepare_semantics(first, model, None)
            other = self.independent_context(Path(directory) / "b", count=3)
            other.memory_account_namespace = "b" * 64
            model.reset_mock()
            prepare_semantics(other, model, None)
            self.assertEqual(model.decide.call_count, 2)
            changed = self.independent_context(Path(directory) / "c", count=3)
            changed.fields.reverse()
            model.reset_mock()
            def revised(task, request, **kwargs):
                result = decision(task, request, **kwargs)
                if task == "analyze_dataset_semantics":
                    result.decision["dataset"]["interpretation"] = "Revised interpretation"
                return result
            model.decide.side_effect = revised
            prepare_semantics(changed, model, None)
            self.assertEqual(model.decide.call_count, 2)
            self.assertEqual(model.decide.call_args.args[1]["target_field_ids"], ["f2", "f1", "f0"])

    def test_independent_cache_hits_commit_as_one_checkpoint(self):
        from unittest.mock import patch
        from alpha_research.workflows.regular import semantic_field_plan
        with tempfile.TemporaryDirectory() as directory:
            first = self.independent_context(Path(directory) / "a")
            model = Mock()
            model.decide.side_effect = decision
            prepare_semantics(first, model, None)
            second = self.independent_context(Path(directory) / "b")
            second.fields.reverse()
            model.reset_mock()
            with patch.object(semantic_field_plan, "atomic_write_json",
                              wraps=semantic_field_plan.atomic_write_json) as writes:
                profile, digest = prepare_semantics(second, model, None)
            self.assertEqual(model.decide.call_count, 1)  # Dataset input order changed.
            self.assertEqual(writes.call_count, 2)  # Frozen plan + entire cached prefix.
            self.assertEqual(load_semantics(second, digest), profile)

    def test_independent_cache_invalidates_only_changed_field_diagnostics(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as directory:
            first = self.independent_context(Path(directory) / "a", count=3)
            second = self.independent_context(Path(directory) / "b", count=3)
            first.test_diagnostics = [{"field_id": row["id"], "observation": 1} for row in first.fields]
            second.test_diagnostics = copy.deepcopy(first.test_diagnostics)
            second.test_diagnostics[1]["observation"] = 2
            model = Mock()
            model.decide.side_effect = decision
            with patch("alpha_research.workflows.regular.semantic_analysis.project_field_diagnostics",
                       side_effect=lambda ctx: {"field_diagnostics": ctx.test_diagnostics}):
                prepare_semantics(first, model, None)
                model.reset_mock()
                profile, digest = prepare_semantics(second, model, None)
                self.assertEqual(model.decide.call_count, 2)
                self.assertEqual(model.decide.call_args.args[1]["target_field_ids"], ["f1"])
                self.assertEqual(load_semantics(second, digest), profile)

    def test_managed_semantic_cache_binds_field_notes_rules_and_model_route(self):
        from alpha_research.agents.reasoner import ResearchReasoner
        from alpha_research.agents.decisions import DecisionIdentity
        from alpha_research.state.fingerprint import fingerprint_json
        from alpha_research.integrations.model.errors import ModelError
        notes = {}
        route = {"model": "first"}
        rules = ["rule A"]
        knowledge, invocations, packs = Mock(), Mock(), Mock()
        def build_pack(task, request):
            ids = request.get("target_field_ids", [])
            return {"schema_version": 1, "task": task, "l1_rules": list(rules),
                    "l2_field_notes": [{"field_id": field, "content": notes[field]}
                                       for field in sorted(ids) if field in notes],
                    "l2_operator_notes": [], "l3_evidence": [],
                    "l2_lookup_gaps": {"field_ids": sorted(set(ids) - notes.keys()), "operator_names": []}}
        knowledge.build_pack.side_effect = build_pack
        invocations.route_fingerprint.side_effect = lambda task: fingerprint_json([task, route])
        invocations.invoke.side_effect = lambda req: decision(req.task, req.context)
        packs.retain.return_value = {"source_ref": "fixture"}
        reasoner = ResearchReasoner(knowledge, invocations, packs)
        with tempfile.TemporaryDirectory() as directory:
            def run(name, *, stopped=lambda: False):
                ctx = self.independent_context(Path(directory) / name, count=3)
                identity = DecisionIdentity.create(research_id=ctx.research_id, batch_dir=ctx.batch_dir)
                return prepare_semantics(ctx, reasoner, identity, stopped=stopped)
            run("first")
            self.assertEqual(invocations.invoke.call_count, 2)
            self.assertEqual(knowledge.build_pack.call_count, 2)
            notes["f1"] = "New field evidence"
            invocations.reset_mock()
            knowledge.reset_mock()
            run("note")
            self.assertEqual(invocations.invoke.call_count, 1)
            actual = invocations.invoke.call_args.args[0].context
            self.assertEqual(actual["target_field_ids"], ["f1"])
            self.assertEqual(actual["knowledge_pack"]["l2_field_notes"], [{"field_id": "f1", "content": notes["f1"]}])
            self.assertEqual(knowledge.build_pack.call_count, 2)
            rules.append("rule B")
            invocations.reset_mock()
            run("rules")
            self.assertEqual(invocations.invoke.call_count, 2)
            self.assertEqual(invocations.invoke.call_args.args[0].context["target_field_ids"], ["f0", "f1", "f2"])
            route["model"] = "second"
            invocations.reset_mock()
            with self.assertRaises(ResearchError):
                run("resume", stopped=lambda: invocations.invoke.call_count >= 1)
            route["model"] = "third"
            invocations.reset_mock()
            knowledge.reset_mock()
            with self.assertRaisesRegex(ModelError, "frozen semantic model route"):
                run("resume")
            invocations.invoke.assert_not_called()
            knowledge.build_pack.assert_not_called()

    def test_independent_policy_does_not_reuse_legacy_packet_as_fields(self):
        with tempfile.TemporaryDirectory() as directory:
            first = context(Path(directory) / "legacy", count=3)
            first.memory_account_namespace = "a" * 64
            model = Mock()
            model.decide.side_effect = decision
            prepare_semantics(first, model, None)
            second = self.independent_context(Path(directory) / "new", count=3)
            model.reset_mock()
            prepare_semantics(second, model, None)
            self.assertEqual(model.decide.call_count, 1)
            self.assertEqual(model.decide.call_args.args[0], "analyze_field_semantics")
            self.assertEqual(model.decide.call_args.args[1]["target_field_ids"], ["f0", "f1", "f2"])

    def test_full_pool_packets_and_same_source_reuse(self):
        with tempfile.TemporaryDirectory() as directory:
            first = context(Path(directory) / "a")
            model = Mock()
            model.decide.side_effect = decision
            profile, sha = prepare_semantics(first, model, None)
            self.assertEqual(len(profile["fields"]), 10)
            self.assertEqual([len(c.args[1]["fields"]) for c in model.decide.call_args_list], [10, 8, 2])
            self.assertEqual(load_semantics(first, sha), profile)
            model.reset_mock()
            second = context(Path(directory) / "b")
            self.assertEqual(prepare_semantics(second, model, None), (profile, sha))
            model.decide.assert_not_called()
            second = context(Path(directory) / "c")
            second.fields[0]["description"] = "Changed forecast"
            prepare_semantics(second, model, None)
            self.assertEqual(model.decide.call_count, 2)
            self.assertEqual([c.args[0] for c in model.decide.call_args_list],
                             ["analyze_dataset_semantics", "analyze_field_semantics"])
            record = read_json(second.batch_dir / "dataset_semantic_profile.json")
            self.assertEqual(record["analysis_calls"][-1]["packet_cache_origin"], first.research_id)

    def test_fresh_batch_reuses_exact_dataset_and_completed_packet_from_partial_batch(self):
        with tempfile.TemporaryDirectory() as directory:
            first = context(Path(directory) / "a")
            model = Mock()
            model.decide.side_effect = decision
            with self.assertRaises(ResearchError):
                prepare_semantics(first, model, None, stopped=lambda: model.decide.call_count >= 2)
            self.assertEqual(model.decide.call_count, 2)
            model.reset_mock()
            second = context(Path(directory) / "b")
            profile, digest = prepare_semantics(second, model, None)
            self.assertEqual(model.decide.call_count, 1)
            self.assertEqual(model.decide.call_args.args[0], "analyze_field_semantics")
            self.assertEqual(model.decide.call_args.args[1]["target_field_ids"], ["f8", "f9"])
            saved = read_json(second.batch_dir / "dataset_semantic_profile.json")
            self.assertEqual(saved["analysis_calls"][0]["dataset_cache_origin"], first.research_id)
            self.assertEqual(saved["analysis_calls"][1]["packet_cache_origin"], first.research_id)
            self.assertEqual(load_semantics(second, digest), profile)
            saved["analysis_calls"][0]["dataset_request_sha256"] = "0" * 64
            with self.assertRaises(ResearchError):
                validate_record(saved, semantic_inputs(second), complete=True)

    def test_dataset_cache_rejects_wrong_account_or_tampered_payload(self):
        from alpha_research.workflows.regular.semantic_analysis import (
            _dataset_cache_path, _dataset_request, stable_semantic_inputs,
        )
        with tempfile.TemporaryDirectory() as directory:
            first = context(Path(directory) / "a")
            first.memory_account_namespace = "a" * 64
            model = Mock()
            model.decide.side_effect = decision
            with self.assertRaises(ResearchError):
                prepare_semantics(first, model, None, stopped=lambda: model.decide.call_count >= 1)
            request = _dataset_request(stable_semantic_inputs(semantic_inputs(first)))
            original = read_json(_dataset_cache_path(first, request))
            second = context(Path(directory) / "b")
            second.memory_account_namespace = "b" * 64
            # A record copied into another account's path is not valid there.
            atomic_write_json(_dataset_cache_path(second, request), original)
            model.reset_mock()
            with self.assertRaises(ResearchError):
                prepare_semantics(second, model, None, stopped=lambda: model.decide.call_count >= 1)
            self.assertEqual(model.decide.call_args.args[0], "analyze_dataset_semantics")
            original["dataset"]["description_excerpt"] = "fabricated excerpt"
            atomic_write_json(_dataset_cache_path(first, request), original)
            third = context(Path(directory) / "c")
            third.memory_account_namespace = first.memory_account_namespace
            model.reset_mock()
            prepare_semantics(third, model, None)
            self.assertEqual(model.decide.call_count, 3)

    def test_dataset_cache_does_not_override_an_open_checkpoint(self):
        with tempfile.TemporaryDirectory() as directory:
            first = context(Path(directory) / "a")
            second = context(Path(directory) / "b")
            model = Mock()
            model.decide.side_effect = decision
            with self.assertRaises(ResearchError):
                prepare_semantics(first, model, None, stopped=lambda: True)
            with self.assertRaises(ResearchError):
                prepare_semantics(second, model, None, stopped=lambda: model.decide.call_count >= 1)
            model.reset_mock()
            prepare_semantics(first, model, None)
            self.assertEqual(model.decide.call_count, 3)
            self.assertEqual(model.decide.call_args_list[0].args[0], "analyze_dataset_semantics")

    def test_stable_semantics_reuses_when_only_screening_statistics_change(self):
        with tempfile.TemporaryDirectory() as directory:
            first = context(Path(directory) / "a")
            first.fields[0].update(coverage=0.8, alphaCount=20)
            model = Mock()
            model.decide.side_effect = decision
            profile, original_sha = prepare_semantics(first, model, None)
            self.assertNotIn("coverage", model.decide.call_args_list[0].args[1]["fields"][0])
            second = context(Path(directory) / "b")
            second.fields[0].update(coverage=0.9, alphaCount=21)
            model.reset_mock()
            reused, digest = prepare_semantics(second, model, None)
            self.assertEqual(reused, profile)
            self.assertNotEqual(digest, original_sha)
            model.decide.assert_not_called()
            self.assertEqual(load_semantics(second, digest), profile)
            record = read_json(second.batch_dir / "dataset_semantic_profile.json")
            self.assertEqual(record["origin_inputs"]["fields"][0]["coverage"], 0.8)
            self.assertEqual(record["origin_research_id"], first.research_id)
            record["origin_inputs"]["fields"][0]["units"] = "EUR"
            atomic_write_json(second.batch_dir / "dataset_semantic_profile.json", record)
            with self.assertRaises(BatchRecoveryRequired):
                load_semantics(second, digest)

    def test_symlinked_shared_cache_is_not_read_or_written(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            outside = root / "outside"
            outside.mkdir()
            for name in (".semantic_profiles", ".semantic_packets"):
                try:
                    (root / name).symlink_to(outside, target_is_directory=True)
                except (OSError, NotImplementedError) as exc:
                    self.skipTest(f"directory symlink unavailable: {type(exc).__name__}")
            first = context(root / "a")
            second = context(root / "b")
            model = Mock()
            model.decide.side_effect = decision
            prepare_semantics(first, model, None)
            model.reset_mock()
            prepare_semantics(second, model, None)
            # A rejected optional cache cannot substitute a result or write
            # through a symlink. The case-local semantic analysis still runs.
            self.assertEqual(model.decide.call_count, 3)
            self.assertEqual(list(outside.iterdir()), [])

    def test_stop_resumes_at_original_packet(self):
        with tempfile.TemporaryDirectory() as directory:
            first = context(Path(directory) / "a")
            model = Mock()
            model.decide.side_effect = decision
            with self.assertRaises(ResearchError):
                prepare_semantics(first, model, None, stopped=lambda: model.decide.call_count >= 2)
            record = read_json(first.batch_dir / "dataset_semantic_profile.json")
            self.assertEqual(len(record["profile"]["fields"]), 8)
            model.reset_mock()
            profile, sha = prepare_semantics(first, model, None)
            self.assertEqual(model.decide.call_count, 1)
            self.assertEqual(model.decide.call_args.args[1]["target_field_ids"], ["f8", "f9"])
            self.assertEqual(load_semantics(first, sha), profile)

    def test_unknown_is_explicit_and_forged_metadata_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            first = context(Path(directory) / "a", count=1)
            model = Mock()
            model.decide.side_effect = decision
            profile, sha = prepare_semantics(first, model, None)
            self.assertIsNone(profile["fields"][0]["attributes"]["forecast_horizon"])
            path = first.batch_dir / "dataset_semantic_profile.json"
            record = read_json(path)
            record["profile"]["fields"][0]["attributes"]["unit"]["value"] = "EUR"
            with self.assertRaises(ResearchError):
                validate_record(record, semantic_inputs(first), complete=True)
            atomic_write_json(path, record)
            with self.assertRaises(BatchRecoveryRequired):
                load_semantics(first, sha)

    def test_exact_identity_reordering_needs_no_extra_call(self):
        with tempfile.TemporaryDirectory() as directory:
            first = context(Path(directory) / "a")
            model = Mock()

            def reversed_packet(task, request, **kwargs):
                result = decision(task, request, **kwargs)
                if task == "analyze_field_semantics":
                    result.decision["fields"].reverse()
                return result

            model.decide.side_effect = reversed_packet
            profile, sha = prepare_semantics(first, model, None)
            self.assertEqual([row["field_id"] for row in profile["fields"]],
                             [row["id"] for row in first.fields])
            self.assertEqual(model.decide.call_count, 3)
            self.assertEqual(load_semantics(first, sha), profile)

    def test_invalid_field_evidence_repairs_only_original_packet(self):
        with tempfile.TemporaryDirectory() as directory:
            first = context(Path(directory) / "a")
            model = Mock()

            def bad_then_repaired(task, request, **kwargs):
                result = decision(task, request, **kwargs)
                if task == "analyze_field_semantics" and request["round_index"] == 1:
                    if "validation_feedback" in request:
                        result.call_id += "-repair"
                    else:
                        result.decision["fields"][0]["attributes"]["unit"]["value"] = "fabricated-unit"
                return result

            model.decide.side_effect = bad_then_repaired
            with self.assertLogs("alpha_runtime.alpha_research.workflows.regular.semantic_analysis",
                                 level="WARNING") as captured:
                profile, sha = prepare_semantics(first, model, None)
            self.assertEqual(model.decide.call_count, 4)
            original, repair = [call.args[1] for call in model.decide.call_args_list[-2:]]
            self.assertEqual(repair["target_field_ids"], ["f8", "f9"])
            self.assertEqual({k: v for k, v in repair.items() if k != "validation_feedback"}, original)
            self.assertIn("field row 1", repair["validation_feedback"]["reason"])
            self.assertIn("unit metadata is not source-bound", captured.output[0])
            self.assertNotIn("fabricated-unit", captured.output[0])
            saved = read_json(first.batch_dir / "dataset_semantic_profile.json")
            self.assertEqual(saved["analysis_calls"][-1]["repair_of_call_id"],
                             "analyze_field_semantics1")
            self.assertEqual(load_semantics(first, sha), profile)

    def test_exhausted_repair_preserves_accepted_prefix(self):
        with tempfile.TemporaryDirectory() as directory:
            first = context(Path(directory) / "a")
            model = Mock()

            def invalid(task, request, **kwargs):
                result = decision(task, request, **kwargs)
                if task == "analyze_field_semantics" and request["round_index"] == 1:
                    result.decision["fields"][0]["field_id"] = "outside"
                return result

            model.decide.side_effect = invalid
            with self.assertRaisesRegex(SemanticDecisionRejected, "captured packet"):
                prepare_semantics(first, model, None)
            saved = read_json(first.batch_dir / "dataset_semantic_profile.json")
            self.assertEqual(len(saved["profile"]["fields"]), 8)
            self.assertEqual(len(saved["analysis_calls"]), 2)
            self.assertFalse(saved["complete"])
            self.assertEqual(model.decide.call_count, 4)

    def test_optional_source_metadata_keeps_field_packet_and_unknowns(self):
        with tempfile.TemporaryDirectory() as directory:
            first = context(Path(directory) / "optional", count=2)
            first.field_metadata_policy = "optional_enrichment_v1"
            first.fields[0].pop("description")
            first.fields[0].pop("units")
            first.dataset_selection["description"] = None
            model = Mock()
            def optional_decision(task, request, **kwargs):
                self.assertEqual(request["field_metadata_policy"], "optional_enrichment_v1")
                if task == "analyze_dataset_semantics":
                    payload = {"dataset": {"description_excerpt": None, "interpretation": "Dataset definition unknown",
                        "uncertainties": ["Dataset description missing"], "attributes": dict.fromkeys(DATASET_ATTRIBUTES)}}
                else:
                    payload = {"fields": [{"field_id": row["id"], "description_excerpt": row.get("description"),
                        "interpretation": "Observed numeric field; economic meaning uncertain",
                        "semantic_role": "unknown", "signal_use": "unknown",
                        "uncertainties": ["Publication timing and meaning require research"],
                        "attributes": dict.fromkeys(FIELD_ATTRIBUTES)} for row in request["fields"]]}
                return SimpleNamespace(decision=payload, call_id=task, identity=SimpleNamespace(session_id="test-session"))
            model.decide.side_effect = optional_decision
            profile, digest = prepare_semantics(first, model, None)
            self.assertEqual(len(profile["fields"]), 2)
            self.assertIsNone(profile["fields"][0]["description_excerpt"])
            self.assertEqual(load_semantics(first, digest), profile)
            record = read_json(first.batch_dir / "dataset_semantic_profile.json")
            record["profile"]["fields"][0]["description_excerpt"] = "invented"
            with self.assertRaises(ResearchError):
                validate_record(record, semantic_inputs(first), complete=True)

    def test_missing_source_stops_before_model(self):
        with tempfile.TemporaryDirectory() as directory:
            first = context(Path(directory) / "a")
            first.dataset_selection["description"] = None
            model = Mock()
            with self.assertRaises(ResearchError):
                prepare_semantics(first, model, None)
            model.decide.assert_not_called()


if __name__ == "__main__":
    unittest.main()
