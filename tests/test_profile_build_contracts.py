"""DP-01 to DP-12 offline contracts. No platform requests or live providers."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from tests.portable_temp import TemporaryDirectory
from alpha_research.agents.registry import bundled_registry_path, load_registry
from alpha_research.application.cognition_evidence import CognitionEvidence
from alpha_research.application.profile_build import ProfileBuilder
from alpha_research.application.profile_build_state import ProfileBuildState, ProfilePlanStore
from alpha_research.application.profile_commands import ProfileCommands
from alpha_research.application.profile_planning import ProfilePlanner, admit_profile_plan
from alpha_research.application.queries.cognition import cognition_status
from alpha_research.application.queries.data_profiles import DataProfiles
from alpha_research.config import default_config
from alpha_research.domain.catalog import CatalogVersionChanged
from alpha_research.domain.cognition_tasks import CognitionTask
from alpha_research.domain.profile_build import ProfileBuildRequest, ProfilePlanConflict, STAGES
from alpha_research.integrations.brain.catalog_evidence import LocalProfileCatalog
from alpha_research.integrations.brain.runtime.catalog_requests import CatalogQuery
from alpha_research.knowledge.intelligence_contracts import KnowledgeKey, proposal
from alpha_research.knowledge.intelligence_repository import IntelligenceRepository
from alpha_research.knowledge.profile_diagnostics import diagnostic_counts
from alpha_research.knowledge.profile_query import profile_hints
from alpha_research.knowledge.profile_semantics import body_for, semantic_input
from alpha_research.knowledge.research_hint_projection import project_research_hints
from alpha_research.knowledge.taxonomy_query import TaxonomyQuery
from alpha_research.knowledge.taxonomy_revision import revision
from alpha_research.state.fingerprint import fingerprint_json
from workbench.application.commands import WorkbenchCommands

SCOPE = {"region": "USA", "delay": 1, "universe": "TOP3000"}
ORIGIN = "https://offline.invalid"


def payload(**kwargs):
    return {**SCOPE, "schema_version": 1, "operation_id": uuid4().hex, "mode": "build_missing",
            "target": {"kind": "scope"}, "stages": list(STAGES), "maximum": 10,
            "lead": "codex", "executor": "codex", "max_model_calls": 500, "max_reported_tokens": 50000,
            **kwargs}


def field(i, dataset="d1"):
    return {"id": f"f{i:03d}", "dataset": {"id": dataset}, "description": "earnings estimate",
            "type": "MATRIX", "units": "USD"}


class Journal:
    def __init__(self):
        self.saved = {}
        self.replays = 0
        self.extra = {}

    def usage(self):
        return {"attempts": len(self.saved), "successful": len(self.saved), "reported_tokens": 10*len(self.saved),
                "unknown_usage_attempts": 0, "blocked": False, **self.extra}

    def port(self, item, replay):
        def decide(task, context):
            if fingerprint_json(context) != item["input_sha256"]:
                raise AssertionError("changed decision input")
            if replay:
                self.replays += 1
                return self.saved[item["item_id"]]
            if item["item_id"] in self.saved:
                raise AssertionError("duplicate dispatch")
            if task == "discover_data_taxonomy_v2":
                is_field = context["kind"] == "field_catalog"
                rule = {"id": "r", "axis": "field_family" if is_field else "economic_domain",
                        "label": "Earnings", "attribute": "description", "matcher": "token", "value": "earnings"}
                decision = {"rules": [rule], "exclusive_axes": [rule["axis"]], "limitations": [],
                            "rationale": "native descriptions", "semantic_profile": {"claims": [], "relations": []}}
            else:
                member = context["member_evidence"][0]["id"]
                decision = {"claims": [{"axis": "economic_object", "statement": "Expected earnings",
                                        "support_member_ids": [member], "limitations": "Inferred only"}],
                            "limitations": []}
            result = {"call_id": uuid4().hex, "research_id": "intelligence:fixture", "decision": decision}
            self.saved[item["item_id"]] = result
            return result
        return SimpleNamespace(decide=decide)


class ProfileContracts(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.knowledge = self.root / "knowledge"
        self.knowledge.mkdir()
        (self.knowledge / ".catalog-snapshot-key").write_bytes(b"a" * 32)
        self.catalog = LocalProfileCatalog.for_account(self.knowledge, "reader", ORIGIN)
        self.repo = IntelligenceRepository(self.knowledge)
        self.store = ProfilePlanStore(self.root)
        self.planner = ProfilePlanner(self.store, self.catalog, self.repo)
        self.snapshot = {"config": default_config(), "registry": load_registry(bundled_registry_path())}
        self.save([{"id": "d1", "description": "earnings expectations", "category": {"id": "cat"}},
                   {"id": "d2", "description": "earnings estimates"}])
        self.save([field(1), field(2), {"id": "z", "dataset": "d1", "type": "GROUP"}], "d1")
        self.save([field(3, "d2")], "d2")
        runtime = SimpleNamespace(snapshot_root=self.knowledge, state_root=self.root / "state",
                                  client=SimpleNamespace(catalog_account="reader", base_url=ORIGIN))
        self.local = DataProfiles(runtime, profile_root=self.knowledge)

    def save(self, rows, dataset=None, retain=True):
        query = CatalogQuery.create("get_datafields" if dataset else "get_datasets",
                                    {**SCOPE, "dataset_id": dataset}, ORIGIN)
        self.catalog.repository.save(query, rows)
        if retain:
            return (self.catalog.fields(SCOPE, dataset, retain=True) if dataset
                    else self.catalog.current(SCOPE, retain=True))

    def preview(self, **kwargs):
        req = ProfileBuildRequest.parse(payload(**kwargs))
        public = self.planner.preview(req, self.snapshot)
        plan = self.store.load(req.operation_id, public["plan_sha256"])
        return plan

    def execute(self, plan, *, journal=None, state=None, publisher=None, stop=None):
        journal = journal or Journal()
        state = state or ProfileBuildState(self.root / plan["plan_id"])
        rows = {k: self.catalog.read_verified_catalog(v) for k, v in plan["sources"].items()}
        return ProfileBuilder(state, self.repo, publisher or self.repo, decisions=journal.port, usage=journal.usage,
                              check_stop=stop or (lambda: None)).run(plan, rows)

    def test_all_stages_full_partitions_unknown_coverage_and_frozen_hints(self):
        plan = self.preview()
        self.assertEqual(plan["status"], "READY")
        self.assertEqual(plan["uncategorized_count"], 1)
        self.assertEqual(plan["pending_family_partitions"], 2)
        self.assertEqual(plan["targets_total"], 4)
        result = self.execute(plan)
        self.assertEqual(result["status"], "PUBLISHED")
        self.assertEqual(result["semantic_total"], 8)
        self.assertEqual(result["semantic_evaluated"], 8)
        self.assertEqual(result["semantic_usable"], 7)
        self.assertEqual(result["unknown"], 1)
        self.assertEqual(result["model_calls"], 10)
        read = self.local.query(kind="fields", **SCOPE, dataset_id="d1")
        f, _, z = read["items"]
        self.assertEqual((f["semantic_status"], z["semantic_reason"]), ("PROPOSED", "DESCRIPTION_UNAVAILABLE"))
        family = f["family_refs"][0]
        fields = self.catalog.fields(SCOPE, "d1")
        view = TaxonomyQuery(self.repo).read(fields, "dataset_taxonomy")
        self.assertEqual(view["classified_profiles"]["contract"], "classified_profiles_v2")
        self.assertNotEqual(family["family_id"], self.local.query(
            kind="fields", **SCOPE, dataset_id="d2")["items"][0]["family_refs"][0]["family_id"])
        target = {**SCOPE, "dataset_id": "d1", "family_id": family["family_id"],
                  "taxonomy_sha256": family["taxonomy_sha256"]}
        pages = [self.local.family_members(**target, page=i, page_size=1) for i in (1, 2)]
        self.assertEqual([p["items"][0]["id"] for p in pages], ["f001", "f002"])
        self.assertEqual(pages[0]["semantics"]["status"], "PROPOSED")
        self.assertEqual(pages[0]["diagnostics"]["dimensions"]["update_cadence"]["unmeasured"], 2)
        with self.assertRaises(CatalogVersionChanged):
            self.local.family_members(**{**target, "taxonomy_sha256": "1"*64})
        self.assertEqual(self.local.dataset_profile(**SCOPE, dataset_id="d1")[
            "individual_dataset_semantics"]["status"], "PROPOSED")
        hints = profile_hints(self.repo, fields, view)
        projected = project_research_hints({"items": hints}, {"f002"})
        self.assertEqual(projected["items"][0]["field_ids"], ["f002"])
        self.assertFalse(project_research_hints({"items": hints}, {"z"})["items"])
        plan2 = self.preview()
        self.assertEqual(plan2["estimated_model_calls"], 0)
        reused = self.execute(plan2)
        self.assertEqual((reused["reused"], reused["unknown"]), (11, 1))
        selected = self.preview(target={"kind": "family", **{k: v for k, v in target.items() if k not in SCOPE}},
                                stages=["family_semantics", "field_semantics"])
        self.assertEqual((selected["targets_total"], selected["planned_items"]), (2, 3))

    def test_101_objects_are_not_truncated_and_budget_resumes_new_plan(self):
        self.save([field(i) for i in range(101)], "d1")
        args = {"target": {"kind": "datasets", "dataset_ids": ["d1"]}, "stages": ["field_semantics"],
                "maximum": 100}
        plan = self.preview(**args, max_model_calls=2)
        self.assertEqual((plan["planned_items"], plan["pack_count"], plan["status"]), (101, 2, "PARTIAL"))
        req = ProfileBuildRequest.parse(plan["request"])
        with self.assertRaises(ProfilePlanConflict):
            admit_profile_plan(self.store, self.catalog, CognitionTask.parse(req.command(plan["state_sha256"])),
                               plan["model"]["selection"], self.snapshot, plan["plan_id"])
        report = self.execute(plan)
        self.assertEqual((report["pending"], report["processed"], report["model_calls"]), (99, 2, 2))
        next_plan = self.preview(**args)
        self.assertEqual(next_plan["reusable_items"], 2)
        self.assertEqual(self.execute(next_plan)["semantic_usable"], 101)

    def test_missing_partition_requires_partial_and_invalid_explicit_members_fail(self):
        self.save([field(1, "d2")], "d2", retain=False)
        plan = self.preview(stages=["field_semantics"])
        self.assertEqual((plan["missing_partitions"], plan["targets_total"]), (["d2"], None))
        request = ProfileBuildRequest.parse(plan["request"])
        task = CognitionTask.parse(request.command(plan["state_sha256"], True))
        admit_profile_plan(self.store, self.catalog, task, plan["model"]["selection"], self.snapshot, plan["plan_id"])
        self.assertEqual(self.execute(plan)["status"], "PARTIAL")
        with self.assertRaises(ValueError):
            self.preview(target={"kind": "fields", "fields": [{"dataset_id": "d1", "field_ids": ["bad"]}]},
                         stages=["field_semantics"])
        with self.assertRaises(ValueError):
            self.preview(target={"kind": "category", "category_id": "other"})
        self.assertEqual(self.preview(target={"kind": "category", "category_id": "cat"})["dataset_count"], 1)

    def test_contract_invalid_inputs_and_scope_101(self):
        for change in ({"maximum": True}, {"max_model_calls": 0}, {"allow_model_call": True},
                       {"stages": []}, {"stages": ["field_semantics"]*2}, {"mode": "reclassify"},
                       {"mode": "rebuild_selected"}, {"target": {"kind": "datasets", "dataset_ids": ["d1"]*2}},
                       {"target": {"kind": "fields", "fields": []}}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                ProfileBuildRequest.parse(payload(**change))
        self.save([{"id": f"d{i:03d}", "description": "earnings"} for i in range(101)])
        plan = self.preview(stages=["dataset_taxonomy"], maximum=3)
        self.assertEqual(len(plan["items"][0]["sample_ids"]), 3)
        self.assertEqual(self.execute(plan)["coverage"]["classified"], 101)
        self.assertEqual(self.execute(self.preview(stages=["dataset_taxonomy"], mode="reclassify"))["model_calls"], 0)

    def test_rebind_requires_archived_input_and_stable_meaning(self):
        args = {"target": {"kind": "fields", "fields": [{"dataset_id": "d1", "field_ids": ["f001"]}]},
                "stages": ["field_semantics"]}
        first = self.execute(self.preview(**args))
        self.save([{**field(1), "coverage": 0.2, "alphaCount": 33}], "d1")
        new = self.execute(self.preview(**args))
        self.assertEqual((new["model_calls"], new["rebound"]), (0, 1))
        row = self.local.query(**SCOPE, kind="fields", dataset_id="d1")["items"][0]
        self.assertEqual(row["semantic_evidence"]["rebind"]["previous_record_sha256"], first["receipt"]["sha256"])
        self.save([{**field(1), "description": "changed forecasts"}], "d1")
        self.assertEqual(self.preview(**args)["estimated_model_calls"], 1)

    def test_frozen_admission_replay_checks_sources_account_operation_and_cfg(self):
        plan = self.preview(stages=["dataset_semantics"])
        req = ProfileBuildRequest.parse(plan["request"])
        digest = plan["state_sha256"]
        self.assertEqual(self.planner.preview(req, self.snapshot)["plan_sha256"], digest)
        with self.assertRaises(ProfilePlanConflict):
            self.planner.preview(ProfileBuildRequest.parse({**req.payload(), "maximum": 21}), self.snapshot)
        command = req.command(digest)
        task = CognitionTask.parse(command)
        with self.assertRaises(ValueError):
            CognitionTask.parse(command + ["--sample-size", "3"])
        selection = plan["model"]["selection"]
        for wrong in (LocalProfileCatalog.for_account(self.knowledge, "other", ORIGIN),
                      LocalProfileCatalog.for_account(self.knowledge, "reader", "https://another.invalid")):
            with self.assertRaises(ProfilePlanConflict):
                admit_profile_plan(self.store, wrong, task, selection, self.snapshot, req.operation_id)
        changed = deepcopy(self.snapshot)
        changed["config"]["model_governance"]["max_calls"] = 2222
        with self.assertRaises(ProfilePlanConflict):
            admit_profile_plan(self.store, self.catalog, task, selection, changed, req.operation_id)
        app = Mock()
        workspace = SimpleNamespace(arguments=(), root=self.root, open=Mock(return_value=app))
        body = {"workflow": "data_cognition", "profile_plan_id": req.operation_id, "plan_sha256": digest,
                **req.roles, "operation_id": req.operation_id, "allow_model_call": True, "accept_partial": False}
        with patch("workbench.application.commands.checked_selection", return_value=selection):
            WorkbenchCommands(workspace).start_cognition(body, None)
            app.start.assert_called_once_with("data_cognition", command, selection, 0, operation_id=req.operation_id)
        row = {"task_id": req.operation_id, "args": command, "models": selection, "workflow": "data_cognition",
               "slots": 0, "status": "running", "active_args": command, "runtime_id": "r", "launch_id": "l"}
        root = self.root / "worker"
        tasks = SimpleNamespace(root=self.root, load=lambda i: row, workspace=lambda i: root,
                                stop_path=lambda i: root / "stop")
        allocator = SimpleNamespace(snapshot=lambda: {"allocations": {req.operation_id: 0}})
        host = CognitionEvidence(tasks, self.catalog, "r", allocator, knowledge=self.repo)
        receipt = host.freeze(task_id=req.operation_id, launch_id="l")
        self.save([{"id": "new"}])
        with self.assertRaises(ProfilePlanConflict):
            admit_profile_plan(self.store, self.catalog, task, selection, self.snapshot, req.operation_id)
        self.assertEqual(receipt, host.freeze(task_id=req.operation_id, launch_id="l"))
        self.execute(plan, state=ProfileBuildState(root))
        self.assertEqual(cognition_status(row, root)["profile_plan"]["processed"], 2)

    def test_no_new_call_after_crash_and_prior_expected_cas_wins(self):
        plan = self.preview(stages=["dataset_taxonomy"])
        state = ProfileBuildState(self.root / "recovery")
        journal = Journal()
        def crash(key, record, *, expected):
            self.repo.publish(key, record, expected=expected)
            raise OSError("lost receipt")
        with self.assertRaises(OSError):
            self.execute(plan, journal=journal, state=state, publisher=SimpleNamespace(publish=crash))
        self.assertEqual(state.progress(plan, plan["items"][0])["state"], "PROPOSAL_READY")
        result = self.execute(plan, journal=journal, state=state)
        self.assertEqual((result["status"], len(journal.saved), journal.replays), ("UNCHANGED", 1, 1))
        self.execute(plan, journal=journal, state=state)
        self.assertEqual(journal.replays, 1)
        stale = self.preview(stages=["dataset_taxonomy"], mode="rediscover")
        other = self.execute(self.preview(stages=["dataset_taxonomy"], mode="rediscover"))
        conflict = self.execute(stale)
        self.assertEqual(conflict["conflict"], 1)
        key = KnowledgeKey(**stale["items"][0]["key"])
        self.assertEqual(self.repo.latest(key)["sha256"], other["receipt"]["sha256"])
        self.assertEqual(self.repo.conflicts(key)["total"], 1)

    def test_stop_token_limits_and_invalid_evidence(self):
        plan = self.preview(stages=["dataset_semantics"], max_reported_tokens=5)
        journal = Journal()
        def stop():
            if journal.saved:
                raise InterruptedError()
        with self.assertRaises(InterruptedError):
            self.execute(plan, journal=journal, stop=stop)
        result = self.execute(plan, journal=journal)
        self.assertEqual((result["model_calls"], result["budget_status"], result["pending"]), (1, "EXCEEDED", 1))
        source = plan["sources"]["scope"]
        key = KnowledgeKey(**plan["items"][0]["key"])
        bad = deepcopy(self.repo.latest(key)["record"]["body"])
        bad["claims"][0]["support_member_ids"] = ["invented"]
        with self.assertRaises(ValueError):
            proposal(key, source, bad, "bad")
        with self.assertRaises(ValueError):
            body_for(key, semantic_input(key, {"d1": {"id": "d1", "name": "example"}}), "a"*64,
                     {"claims": [], "observations": []}, {})
        journal = Journal()
        journal.extra.update(unknown_usage_attempts=1)
        stopped = self.execute(self.preview(stages=["dataset_semantics"], mode="rediscover"), journal=journal)
        self.assertEqual((stopped["budget_status"], stopped["pending"], stopped["model_calls"]), ("UNKNOWN", 2, 0))

    def test_revision_requires_reviewable_prior_and_matching_impact(self):
        plan = self.preview(stages=["dataset_taxonomy"])
        original = self.execute(plan)["receipt"]["sha256"]
        key = KnowledgeKey(**plan["items"][0]["key"])
        spec = self.repo.latest(key)["record"]["body"]["specification"]
        req = {"expected": original, "reason": "native definition check", "specification": spec,
               "reviews": [{"id": "d1", "outcome": "UNKNOWN", "basis": "Insufficient evidence"}]}
        impact = revision(self.repo, key, self.catalog.read_verified_catalog, req)
        self.assertIsNone(impact["reviewed_accuracy"])
        self.assertEqual(self.repo.history(key)["total"], 1)
        req["impact_sha256"] = impact["impact_sha256"]
        with self.assertRaises(CatalogVersionChanged):
            revision(self.repo, key, self.catalog.read_verified_catalog, {**req, "reason": "changed"}, publisher=self.repo)
        revision(self.repo, key, self.catalog.read_verified_catalog, req, publisher=self.repo)
        self.assertEqual(self.repo.history(key)["total"], 2)

    def test_observation_denominator_never_counts_missing_units_as_comparable(self):
        def record(unit):
            obs = {"status": "PARTIAL", "source_sha256": "c"*64, "counts": {"long": 7}, "adapter": None,
                   "window": 20, "sample": "IS", "observed_at": "2020-01-01T00:00:00Z", "method": "mask", "unit": unit}
            return {"effective_scope": SCOPE, "profile": {"diagnostics": {
                "nominal_coverage": {"status": "PARTIAL", "observations": [obs]}}}}
        result = diagnostic_counts({"a": record("USD"), "b": record("USD"), "c": record(None), "d": None})
        dim = result["dimensions"]["nominal_coverage"]
        self.assertEqual((dim["members"], dim["observed"], dim["comparable"], dim["incomparable"]), (4, 3, 2, 1))
        self.assertIsNone(diagnostic_counts({})["dimensions"]["nonzero_ratio"]["comparable_coverage"])

    def test_real_journal_recovery_two_members_and_closed_replay(self):
        from alpha_research.application.cognition_decisions import RecordedCognitionDecisions
        from alpha_research.application.model_factory import build_model_invocations
        from alpha_research.agents.model_contracts import ModelError, ProviderResponse
        plan = self.preview(stages=["dataset_semantics"])
        research_id = "intelligence:" + plan["plan_id"]
        state = ProfileBuildState(self.root / "recorded")
        dispatched = []

        def complete(invocation):
            dispatched.append(invocation.context["entity_id"])
            return ProviderResponse.create({"claims": [], "limitations": []},
                                           usage={"input_tokens": 8, "output_tokens": 3})

        provider = SimpleNamespace(config={"provider": "mock"}, complete=complete)
        invocations = build_model_invocations(provider, self.root / "state",
                                               governance=default_config()["model_governance"])

        def decisions(item, replay):
            return RecordedCognitionDecisions(invocations, research_id=research_id,
                batch_dir=state.directory / "profile_calls" / item["item_id"], allow_model=True, replay_only=replay)

        def usage():
            return invocations.usage_status(research_id)

        def run(stop):
            return ProfileBuilder(state, self.repo, self.repo, decisions=decisions, usage=usage, check_stop=stop).run(
                plan, {k: self.catalog.read_verified_catalog(v) for k, v in plan["sources"].items()})

        def stop():
            if dispatched:
                raise InterruptedError()

        with self.assertRaises(InterruptedError):
            run(stop)
        self.assertEqual(usage()["attempts"], 1)
        report = run(lambda: None)
        self.assertEqual((report["unknown"], report["model_calls"], report["reported_tokens"]), (2, 2, 22))
        with self.assertRaises(ModelError):
            decisions(plan["items"][0], True).decide("discover_dataset_semantics_v2", {"changed": True})
        self.assertEqual(dispatched, ["d1", "d2"])

    def test_explicit_preparation_verifies_retention_without_fetching(self):
        self.save([field(9)], "d1", retain=False)
        account = SimpleNamespace(catalog_account="reader", local_profile_catalog=lambda: self.catalog)
        commands = ProfileCommands(self.root, account=account, credentials={"username": "reader"})
        current = self.catalog.current(SCOPE)["snapshot_sha256"]
        with self.assertRaises(CatalogVersionChanged):
            commands.prepare(**SCOPE, snapshot_sha256="c"*64)
        saved = commands.prepare(**SCOPE, snapshot_sha256=current, target={"kind": "datasets", "dataset_ids": ["d1"]})
        self.assertEqual(list(saved["field_partitions"]), ["d1"])
        self.assertEqual(self.preview(stages=["field_semantics"])["status"], "READY")
