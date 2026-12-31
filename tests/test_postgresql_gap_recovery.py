"""Production-path regressions for the December PostgreSQL recovery review."""

import json
import os
import random
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

import requests

from alpha_research.agents.model_contracts import ProviderResponse
from alpha_research.application.database_catalog import DatabaseCatalog
from alpha_research.application.research_proposals import regular_proposal
from alpha_research.application.qualification_review import RecordedReviews
from alpha_research.application.database import database_scope
from alpha_research.application.task_composition import database_application, observation_service
from alpha_research.domain.catalog_storage import CatalogKey, CatalogStorageError
from alpha_research.domain.operations.access import execution_scope_permitted
from alpha_research.domain.requests import RegularRequest
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.integrations.brain.runtime.database_groups import DatabaseGroups
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.postgresql.batches import ResearchBatchStore
from alpha_research.state.postgresql.simulations import SimulationStore
from alpha_research.workflows.regular.batch_feedback import request_key
from tests.database_case import DatabaseCase, resolved
from tests.postgresql_instance import fixture_records
from workbench.application.database_views import DatabaseViews


class FieldPoolTests(TestCase):
    def test_distinct_admissible_population_and_injectable_draw(self):
        draw = Mock(wraps=random.Random(9).sample)
        catalog = DatabaseCatalog(None, None, None, sample=draw)
        rows = [{"id": f"f{i:03}", "dataset": "demo", "type": "MATRIX"} for i in range(131)]
        for size in (0, 1, 100, 101, 131):
            with self.subTest(size=size), patch.object(catalog, "fields", return_value=("v", rows[:size] * 2)):
                if not size:
                    with self.assertRaisesRegex(CatalogStorageError, "NO_ELIGIBLE_FIELDS"):
                        catalog.pool({"dataset_id": "demo"})
                    continue
                _, selected = catalog.pool({"dataset_id": "demo"})
                self.assertEqual(len(set(selected)), min(100, size))
                if size <= 100:
                    self.assertEqual(selected, [r["id"] for r in rows[:size]])
                    draw.assert_not_called()
                else:
                    draw.assert_called_with([r["id"] for r in rows[:size]], 100)


class ComparisonBudgetTests(TestCase):
    def proposal(self, stages, budget, failed=None, planned=(), *, knowledge=None, refs=None, fields=("z",)):
        fields = [{"id": name} for name in fields]
        rows = []
        for field in fields:
            name = field["id"]
            for index, stage in enumerate(stages):
                comparison = dict(relationship_id=name, stage=stage)
                if stage == "signal":
                    comparison.update(signal_index=index + 1, signal_count=len(stages), parent_expression=None,
                                      structure_fingerprint=str(index) * 64)
                rows.append(dict(field_id=name, research={}, expression=(f"rank({name})", name, f"-{name}")[index],
                                 comparison=comparison))

        if refs is not None:
            rows[0]["knowledge_refs"] = refs

        def decide(task, context):
            if task == "construct_batch":
                return SimpleNamespace(decision={"variants": rows})
            reviews = [dict(expression=row["expression"], reason="synthetic", risks=[], hypothesis_consistent=True,
                            material_risk_unresolved=False, verdict="REJECT" if i == failed else "PASS",
                            components=[dict(c, assessment="informative", contribution="test") for c in row["components"]])
                       for i, row in enumerate(context["variants"])]
            return SimpleNamespace(decision={"reviews": reviews}, call_id="test-review")

        self.decide = Mock(side_effect=decide)
        return regular_proposal(SimpleNamespace(decide=self.decide), {"objective": "synthetic"},
                                {"dataset_id": "demo", "ppa": False, "operators": []}, {},
                                fields=fields, evidence={}, remaining=budget, planned=planned,
                                prior={"observations": []}, knowledge=knowledge or {"items": []})

    def test_adoption_requires_an_exact_reference_in_the_current_field_packet(self):
        stages = ["baseline", "mechanism", "control"]
        method = dict(kind="research_method", id="m", sha256="a" * 64)
        other = dict(kind="signal_pattern", id="off-packet", sha256="b" * 64)
        knowledge = {"items": [method, dict(other, field_ids=["out_of_scope"])]}
        ref = dict(method, impact="Defined the baseline")
        groups, _ = self.proposal(stages, 3, knowledge=knowledge, refs=[ref])
        self.assertEqual(groups[0][0]["research"]["knowledge_refs"], [ref])
        self.assertNotIn("knowledge_refs", groups[0][1]["research"])
        for invalid in ([dict(ref, sha256="c" * 64)], [dict(other, impact="unavailable")],
                        [ref, ref], [dict(ref, impact=" ")]):
            with self.subTest(refs=invalid):
                groups, rejected = self.proposal(stages, 3, knowledge=knowledge, refs=invalid)
                self.assertEqual(groups, [])
                self.assertEqual(rejected[0], {"reason": "knowledge_reference_mismatch",
                                               "expressions": ["rank(z)", "z", "-z"]})
                self.assertEqual([c.args[0] for c in self.decide.call_args_list], ["construct_batch"])

    def test_duplicate_control_rejects_the_whole_comparison_but_not_independent_signals(self):
        planned = [request_key("  z ", {})]
        families, rejected = self.proposal(["baseline", "mechanism", "control"], 3, planned=planned)
        self.assertEqual(families, [])
        self.assertEqual(rejected[0]["reason"], "duplicate_request")
        self.assertEqual(rejected[0]["expressions"], ["rank(z)", "z", "-z"])
        self.assertIn(planned[0], rejected[0]["request_keys"])
        groups, rejected = self.proposal(["signal", "signal"], 1, planned=planned)
        self.assertEqual([row["expression"] for row in groups[0]], ["rank(z)"])
        self.assertEqual(rejected[0]["reason"], "duplicate_request")

    def test_linked_comparison_needs_all_reviews_and_all_three_places(self):
        stages = ["baseline", "mechanism", "control"]
        for budget, failed, expected in ((1, None, 0), (3, 1, 0), (3, None, 3)):
            with self.subTest(budget=budget, failed=failed):
                groups, _ = self.proposal(stages, budget, failed)
                self.assertEqual(sum(map(len, groups)), expected)

    def test_three_comparisons_do_not_split_at_eight(self):
        groups, rejected = self.proposal(["baseline", "mechanism", "control"], 9, fields=("a", "b", "c"))
        self.assertEqual(rejected, [])
        self.assertEqual([[v["field_id"] for v in g] for g in groups], [["a"] * 3 + ["b"] * 3, ["c"] * 3])
        self.assertEqual([v["expression"] for g in groups for v in g],
                         ["rank(a)", "a", "-a", "rank(b)", "b", "-b", "rank(c)", "c", "-c"])

    def test_independent_signals_can_use_the_last_place(self):
        groups, _ = self.proposal(["signal"] * 3, 1, failed=0)
        self.assertEqual([[v["expression"] for v in group] for group in groups], [["z"]])


class GapRecoveryTests(DatabaseCase):
    def start_app(self, *, datasets=("demo",), qualified=False):
        runtime, config = self.production_fixture(datasets=datasets)
        self.brain_account = runtime
        if qualified:
            from tests.audit_case import goal_audit
            goal_audit(self, runtime, "REGULAR")
            self.alphas["/alphas/AA"]["is"].update(sharpe=2.1, fitness=1.4, sharpe_2y=2.0, turnover=.25,
                margin=.001, checks=[{"name": "LOW_SHARPE", "result": "PASS"}])
        provider = Mock(side_effect=self.provider)
        app = self.enterContext(database_application(environment=self.env, runtime=runtime,
            model_factory=lambda model: SimpleNamespace(complete=provider)))
        return app, config, provider

    def interrupt(self, app, config, owner, operation, *, request=None):
        queued = self.register(request, configuration=config)
        tid = queued["task_id"]
        with patch.object(owner, operation, side_effect=TaskStorageError("DATABASE_UNAVAILABLE")):
            app.supervisor.dispatch()
            self.assertEqual(app.supervisor.wait(tid)["status"], "unresolved")
        return tid, self.reader.batches(tid)["rows"][0]

    def recover_regular(self, owner, operation, posts_before):
        app, config, provider = self.start_app()
        tid, batch = self.interrupt(app, config, owner, operation)
        self.assertEqual(len(self.posts), posts_before)
        original = batch["groups"]
        app.supervisor.resume(tid, command="resume", **self.action(tid))
        final = app.supervisor.wait(tid)
        self.assertEqual(final["status"], "completed", final)
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(provider.call_count, 3)
        self.assertEqual(self.occupied(), 0)
        if original:
            self.assertEqual(self.reader.batches(tid)["rows"][0]["groups"], original)
        self.assertEqual(self.sql("SELECT count(*) FROM ar.simulation_intent WHERE account_id=%s AND charged_at IS NOT NULL"), 1)
        self.assertEqual(self.sql("SELECT count(*) FROM ar.alpha_review WHERE account_id=%s"), 1)

    def test_published_group(self):
        self.recover_regular(DatabaseGroups, "prepare", 0)

    def test_prepared_group(self):
        self.recover_regular(DatabaseGroups, "charge", 0)

    def test_charged_group(self):
        self.recover_regular(DatabaseGroups, "submit", 0)

    def test_only_the_original_sender_can_supply_a_late_ack_after_requeue(self):
        grant, charged = self.charged()
        with patch.object(SimulationStore, "retain_ack", side_effect=TaskStorageError("DATABASE_UNAVAILABLE")):
            with self.assertRaisesRegex(TaskStorageError, "DATABASE_UNAVAILABLE"):
                self.groups.submit(grant, charged)
        original = self.groups.read(grant.research_id, "one")
        closed = self.finish(self.task, "unresolved")
        self.lease = uuid4()
        _, later = self.start(self.writer.requeue(closed, action_id=uuid4().hex, command="resume"))
        late_ack = SimpleNamespace(status_code=201, headers={"Location": "/simulations/one"})
        with self.assertRaises(TaskStorageError):
            self.groups.collect(later, original, late_ack)
        with self.assertRaises(TaskStorageError):
            self.groups.submit(later, original)
        self.assertIsNone(self.groups.reconcile(later.research_id, "one")["location"])
        self.assertEqual(self.groups.collect(grant, original, late_ack)["attempt_id"], original["attempt_id"])
        self.assertEqual(self.groups.read(later.research_id, "one")["location"], "/simulations/one")
        self.assertEqual(len(self.posts), 1)

    def test_only_an_exact_intent_command_retries_a_proven_unsent_attempt(self):
        app, config, _ = self.start_app()
        queued = self.register(configuration=config)
        tid, rid = queued["task_id"], queued["research_id"]
        def timeout_send(method, path, **kwargs):
            if method == "POST":
                raise requests.ConnectTimeout()
            return self.network(method, path, **kwargs)
        with patch.object(self.client, "request", side_effect=timeout_send):
            app.supervisor.dispatch()
            self.assertEqual(app.supervisor.wait(tid)["status"], "unresolved")
        batch = self.reader.batches(tid)["rows"][0]
        key, = batch["groups"]
        original = self.groups.read(rid, key)
        self.assertEqual(original["attempt_status"], "PROVEN_UNSENT")
        with database_scope(self.env) as db:
            observed = observation_service(db, self.brain_account).reconcile(tid)
        self.assertEqual(observed["launch_id"], self.reader.inspect(tid)["launch_id"])
        self.assertEqual(self.groups.read(rid, key)["attempt_id"], original["attempt_id"])
        self.assertEqual(self.posts, [])
        app.supervisor.resume(tid, command="intent", target=original["intent_id"], **self.action(tid))
        app.supervisor.wait(tid)
        settled = self.groups.read(rid, key)
        self.assertEqual((settled["intent_id"], settled["charged_at"]), (original["intent_id"], original["charged_at"]))
        self.assertEqual((settled["status"], settled["attempt_no"], len(self.posts)), ("READ_BACK", 2, 1))
        app.supervisor.resume(tid, command="resume", **self.action(tid))
        self.assertEqual(app.supervisor.wait(tid)["status"], "completed")
        self.assertEqual(len(self.posts), 1)

    def test_empty_campaign_retains_catalog_proof_without_claiming_completion(self):
        app, config, provider = self.start_app(datasets=())
        tid = self.register(configuration=config)["task_id"]
        app.supervisor.dispatch()
        self.assertEqual(app.supervisor.wait(tid)["status"], "unresolved")
        self.assertEqual(self.reader.batches(tid)["rows"], [])
        snapshot = self.reader.inspect(tid)
        self.assertEqual(snapshot["scope_issues"], [{"reason": "NO_ELIGIBLE_DATASET"}])
        views = DatabaseViews(SimpleNamespace(reader=self.reader, permits=lambda role: True))
        detail = views.detail(tid, "detail", {"view": "overview"})
        self.assertEqual(detail["scope_issues"], snapshot["scope_issues"])
        self.assertIn("没有符合范围的 Dataset", detail["stop_reason"])
        self.assertFalse({"resume", "continue"}.intersection(detail["available_actions"]))
        db = fixture_records(self.admin, self.account, self.project)
        proof = db.require("research_evidence", kind="empty_scope", usage_key="no-dataset")
        self.assertEqual(db.doc(proof["evidence_id"])["reason"], "NO_ELIGIBLE_DATASET")
        provider.assert_not_called()
        self.assertEqual(self.posts, [])

    def test_scope_after_completed_attribution(self):
        self.recover_regular(ResearchBatchStore, "complete_scope", 1)

    def test_resolve_model_receipts_before_segment_commit(self):
        app, config, provider = self.start_app()
        tid = self.register(configuration=config)["task_id"]
        save = ResearchBatchStore.generation_progress

        def fail_segment(store, *args, **kwargs):
            if kwargs.get("offset") == 0:
                raise TaskStorageError("DATABASE_UNAVAILABLE")
            return save(store, *args, **kwargs)

        with patch.object(ResearchBatchStore, "generation_progress", fail_segment):
            app.supervisor.dispatch()
            self.assertEqual(app.supervisor.wait(tid)["status"], "unresolved")
        self.assertEqual((provider.call_count, len(self.posts)), (2, 0))
        app.supervisor.resume(tid, command="resume", **self.action(tid))
        final = app.supervisor.wait(tid)
        self.assertEqual(final["status"], "completed", final)
        self.assertEqual((provider.call_count, len(self.posts)), (3, 1))

    def test_reject_an_unreviewed_segment_then_replay_the_original_calls(self):
        app, config, provider = self.start_app()
        tid = self.register(configuration=config)["task_id"]
        save = ResearchBatchStore.generation_progress

        def alter_segment(store, *args, offset=None, checkpoint=None):
            if offset == 0:
                checkpoint["groups"][0]["variants"][0]["expression"] = "z"
            return save(store, *args, offset=offset, checkpoint=checkpoint)

        with patch.object(ResearchBatchStore, "generation_progress", alter_segment):
            app.supervisor.dispatch()
            self.assertEqual(app.supervisor.wait(tid)["status"], "unresolved")
        self.assertEqual((provider.call_count, len(self.posts)), (2, 0))
        self.assertEqual(self.sql("SELECT count(*) FROM ar.research_evidence WHERE account_id=%s AND kind='generation_segment'"), 0)
        app.supervisor.resume(tid, command="resume", **self.action(tid))
        self.assertEqual(app.supervisor.wait(tid)["status"], "completed")
        self.assertEqual((provider.call_count, len(self.posts)), (3, 1))

    def test_running_prefix_can_be_consumed_but_cannot_close_the_batch(self):
        runtime, config = self.production_fixture()
        original_request = type(self.client).request.__get__(self.client)
        with patch.object(self.client, "request", original_request):
            self.client.data["/data-fields"].extend(dict(self.client.data["/data-fields"][0], id=f"zz{i:02}") for i in range(11))
            self.refresh(CatalogKey("fields", "USA", 1, "TOP", "demo"))
        read = Event()
        def decide(request):
            if request.task == "construct_batch" and "z" not in request.context["core_fields"]:
                if not read.wait(12):
                    raise AssertionError("The sealed prefix was not consumed during generation")
                return ProviderResponse.create({"variants": [], "reason": "No independent hypothesis for this segment"})
            return self.provider(request)
        provider = Mock(side_effect=decide)
        app = self.enterContext(database_application(environment=self.env, runtime=runtime,
            model_factory=lambda model: SimpleNamespace(complete=provider)))
        tid = self.register(configuration=config)["task_id"]
        save = ResearchBatchStore.generation_progress
        read_group = DatabaseGroups.reconcile
        def observe(groups, *args):
            packet = read_group(groups, *args)
            if packet["status"] == "READ_BACK":
                read.set()
            return packet
        def stop_second(store, grant, batch, *, offset=None, checkpoint=None):
            if offset == 10:
                with self.assertRaises(TaskStorageError):
                    store.complete(grant, batch, cursor=1, report={"generation_complete": True, "generation_outcome": "admitted_families"})
                raise TaskStorageError("DATABASE_UNAVAILABLE")
            return save(store, grant, batch, offset=offset, checkpoint=checkpoint)
        with patch.object(DatabaseGroups, "reconcile", observe), patch.object(ResearchBatchStore, "generation_progress", stop_second):
            app.supervisor.dispatch()
            self.assertEqual(app.supervisor.wait(tid)["status"], "unresolved")
        self.assertTrue(read.is_set())
        self.assertEqual((len(self.posts), provider.call_count), (1, 3))
        self.assertEqual(self.sql("SELECT count(*) FROM ar.research_evidence WHERE account_id=%s AND kind='generation_segment'"), 1)
        self.assertEqual(self.reader.batches(tid)["rows"][0]["status"], "running")
        app.supervisor.resume(tid, command="resume", **self.action(tid))
        self.assertEqual(app.supervisor.wait(tid)["status"], "completed")
        self.assertEqual((len(self.posts), provider.call_count), (1, 4))
        self.assertEqual(self.sql("SELECT count(*) FROM ar.research_evidence WHERE account_id=%s AND kind='generation_segment'"), 2)

    def test_regular_group_requires_a_sealed_plan_with_the_same_members(self):
        self.setup_groups()
        version = self.seed()
        _, grant = self.start()
        self.schedule.freeze_scope(grant)
        batch = self.dispatch(grant, self.schedule.reserve(grant, batch_id="scope1"), version)
        data = dict(group_key="g", settings=self.settings, variants=[self.variant()])
        with self.assertRaises(TaskStorageError):
            self.groups.publish(grant, batch, **data)
        self.seal_transport_plan(grant, batch, self.settings, "g", data["variants"])
        with self.assertRaises(TaskStorageError):
            self.groups.publish(grant, batch, **{**data, "variants": [self.variant("z")]})
        self.assertEqual(self.groups.publish(grant, batch, **data)["status"], "PUBLISHED")
        self.assertEqual(self.posts, [])

    def test_concurrent_first_field_pool_and_revisit_after_catalog_refresh(self):
        version = self.seed()
        req = resolved(RegularRequest("test", "USA", universe="TOP", max_batches=2))
        _, grant = self.start(self.register(req))
        self.schedule.freeze_scope(grant)
        first = self.schedule.reserve(grant, batch_id="first")
        ready = Barrier(2)
        def dispatch(order):
            def select():
                ready.wait(timeout=10)
                return version, order
            return self.schedule.dispatch_selected(grant, first, dispatch_id=order[0], case_key="case",
                                                   platform_run_id="run", select_fields=select)
        with ThreadPoolExecutor(max_workers=2) as pool:
            one, two = pool.map(dispatch, [("a","z"), ("z","a")])
        self.assertEqual((one["pool_id"], one["dispatch_id"]), (two["pool_id"], two["dispatch_id"]))
        self.assertEqual(self.sql("SELECT count(*) FROM ar.research_evidence WHERE account_id=%s AND usage_key='field-pool'"), 1)
        with self.assertRaisesRegex(TaskStorageError, "DISPATCH_SCOPE_CHANGED"):
            self.schedule.dispatch_selected(grant, first, dispatch_id="stale", case_key="other", platform_run_id="run",
                                            select_fields=Mock(side_effect=AssertionError("unexpected catalog read")))
        self.schedule.complete(grant, one, cursor=0, report={"generation_complete": True, "generation_outcome": "no_selected_hypothesis"})
        self.client.data["/data-fields"].reverse()
        self.refresh(CatalogKey("fields", "USA", 1, "TOP", "demo"))
        second = self.schedule.reserve(grant, batch_id="second")
        reused = self.schedule.dispatch_selected(grant, second, dispatch_id="second", case_key="case", platform_run_id="run",
                                                 select_fields=Mock(side_effect=AssertionError("unexpected catalog read")))
        self.assertEqual(reused["pool_id"], one["pool_id"])

    def targeted_regular(self, mode, *, stop_reason=None):
        goal = {"qualification": "CANDIDATE", "count": 1} if stop_reason == "GOAL_REACHED" else None
        app, config, provider = self.start_app(qualified=bool(goal))
        request = resolved(RegularRequest("test", "USA", universe="TOP", mode=mode,
            max_batches=2 if stop_reason else 1, max_simulations=1 if stop_reason else None, goal_criteria=goal))
        tid, batch = self.interrupt(app, config, RecordedReviews, "assess", request=request)
        with self.assertRaises(TaskStorageError):
            app.supervisor.resume(tid, command="batch", target="different-batch", **self.action(tid))
        provider.reset_mock()
        scope = self.recovery_target(tid, batch["batch_id"])
        with self.assertRaisesRegex(TaskStorageError, "OPERATION_CONFLICT"):
            app.supervisor.resume(tid, command="batch", target=dict(scope, batch_revision=scope["batch_revision"] + 1),
                                  **self.action(tid))
        app.supervisor.resume(tid, command="batch", target=scope, **self.action(tid))
        self.assertEqual(app.supervisor.wait(tid)["status"], "unresolved")
        provider.assert_not_called()
        closed, = self.reader.batches(tid)["rows"]
        self.assertEqual((closed["status"], closed["attribution"]), ("completed", "pending"))
        # Replay the permission matrix on the immutable manifest from this real recovery.
        # A completed launch cannot itself issue another operation.
        db = fixture_records(self.admin, self.account, self.project)
        launch = db.require("task_execution", task_id=tid, command_kind="batch")
        run = db.require("research_run", research_id=launch["research_id"])
        bid = launch["target_ref"]
        intent = db.require("simulation_intent", batch_id=bid, kind="regular")["intent_id"]
        for op in ("reconcile", "review"):
            self.assertTrue(execution_scope_permitted(db, launch, run, op, bid, intent))
        self.assertTrue(execution_scope_permitted(db, launch, run, "dispatch", bid))
        self.assertFalse(execution_scope_permitted(db, launch, run, "reconcile", bid, str(uuid4())))
        self.assertFalse(execution_scope_permitted(db, launch, run, "reconcile", "wrong-batch", intent))
        for op in ("submit", "charge", "publish", "model", "attribution"):
            self.assertFalse(execution_scope_permitted(db, launch, run, op, bid, intent))
        self.assertTrue(db.exists("research_event", launch_id=launch["launch_id"],
                                  kind=("regular.batch_resumed", "batch.resumed")))
        self.assertIsNone(self.reader.inspect(tid)["research_stop"])
        scope = self.recovery_target(tid, batch["batch_id"], steps=["attribution", "settle"])
        app.supervisor.resume(tid, command="batch", target=scope, **self.action(tid))
        final = app.supervisor.wait(tid)
        self.assertEqual(final["status"], "partial" if stop_reason else "completed", final)
        if stop_reason:
            stop = final["research_stop"]
            self.assertEqual((stop["reason_code"], stop["charged"], stop["remaining_iterations"]),
                             (stop_reason, 1, 1))
            self.assertEqual(stop["position"], "recovery:" + batch["batch_id"])
            self.assertEqual(stop["launch_id"], final["launch_id"])
            self.assertEqual([ref["alpha_id"] for ref in stop["evidence_refs"]], ["AA"] if goal else [])
        self.assertEqual([c.args[0].task for c in provider.call_args_list], ["attribute_results"])
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(self.reader.batches(tid)["rows"][0]["attribution"], "complete")
        self.assertEqual(self.reader.report("batches", task_id=tid)["rows"][0]["attrs"]["attribution"], "complete")
        self.assertEqual(self.sql("SELECT count(*) FROM ar.research_batch WHERE account_id=%s"), 1)

    def test_targeted_batch(self):
        self.targeted_regular("batch")

    def test_targeted_case(self):
        self.targeted_regular("case")

    def test_goal_at_targeted_case_settlement_precedes_spent_budget(self):
        self.targeted_regular("case", stop_reason="GOAL_REACHED")

    def test_budget_at_targeted_case_settlement_without_another_cursor(self):
        self.targeted_regular("case", stop_reason="EXPRESSION_LIMIT_REACHED")

    def test_review_only_never_redispatches_tags_attributes_or_completes(self):
        app, config, provider = self.start_app()
        tid, batch = self.interrupt(app, config, RecordedReviews, "assess")
        target = self.recovery_target(tid, batch["batch_id"], steps=["review"])
        provider.reset_mock()
        with (patch.object(ResearchBatchStore, "redispatch") as dispatch,
              patch.object(ResearchBatchStore, "complete") as complete,
              patch.object(DatabaseGroups, "verify_tags") as tags):
            app.supervisor.resume(tid, command="batch", target=target, **self.action(tid))
            self.assertEqual(app.supervisor.wait(tid)["status"], "unresolved")
        for operation in (provider, dispatch, complete, tags):
            operation.assert_not_called()
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(self.sql("SELECT count(*) FROM ar.alpha_review WHERE account_id=%s"), 1)
        self.assertEqual(self.reader.batches(tid)["rows"][0]["revision"], batch["revision"])

    def test_two_batches_share_the_case_pool_and_only_their_own_readbacks(self):
        runtime, config = self.production_fixture()
        def network(method, path, **kwargs):
            response = self.network(method, path, **kwargs)
            if method == "POST":
                alpha = f"A{len(self.posts)}"
                self.reads[response.headers["Location"]] = {"status": "COMPLETE", "alpha": alpha}
                self.alphas[f"/alphas/{alpha}"] = {**kwargs["json"], "id": alpha, "tags": [], "is": {"checks": []}}
            return response
        self.client.request = network
        def decide(request):
            response = self.provider(request)
            if request.task == "construct_batch":
                proposal = response.decision
                proposal["variants"][0]["expression"] = ("rank(z)", "z", "rank(rank(z))")[len(self.posts)]
                return ProviderResponse.create(proposal)
            return response
        app = self.enterContext(database_application(environment=self.env, runtime=runtime,
            model_factory=lambda model: SimpleNamespace(complete=decide)))
        with patch.object(DatabaseCatalog, "pool", autospec=True, side_effect=DatabaseCatalog.pool) as draw:
            tasks = []
            for rounds in (2, 1):
                req = resolved(RegularRequest("same scope", "USA", universe="TOP", mode="case", max_batches=rounds))
                task = self.register(req, configuration=config)
                app.supervisor.dispatch()
                final = app.supervisor.wait(task["task_id"])
                self.assertEqual(final["status"], "completed", final)
                tasks.append((task, self.reader.batches(task["task_id"])["rows"]))
            self.assertEqual(draw.call_count, 2)
        (first, pair), (other, single) = tasks
        self.assertEqual((len(pair), len(single), len(self.posts)), (2, 1, 3))
        self.assertEqual((pair[0]["case_id"], pair[0]["pool_id"]), (pair[1]["case_id"], pair[1]["pool_id"]))
        self.assertNotEqual(single[0]["case_id"], pair[0]["case_id"])
        for batch in pair:
            self.assertEqual(self.groups.read(first["research_id"], batch["groups"][0])["case_peers"], ["A1", "A2"])
        self.assertEqual(self.groups.read(other["research_id"], single[0]["groups"][0])["case_peers"], ["A3"])

    def test_targeted_super(self):
        self.drive_native(True, interrupt_review=True)

    def test_retry_of_unsent_optimization_cannot_send_against_a_changed_source(self):
        from alpha_research.domain.requests import OptimizationRequest
        from alpha_research.simulation.settings import to_platform_settings

        runtime, config = self.production_fixture()
        source = dict(id="SRC", type="REGULAR", regular="z", settings=to_platform_settings(self.settings))
        self.alphas["/alphas/SRC"] = dict(source)

        def complete(invocation):
            if invocation.task == "review_native_signal":
                return self.native_review_response(invocation)
            return ProviderResponse.create(dict(hypothesis="test", rationale="synthetic", failure_criterion="test",
                expression="rank(z)", research=self.variant()["research"], **self.optimization_experiment()))

        def timeout(method, path, **kwargs):
            if method == "POST":
                raise requests.ConnectTimeout()
            return self.network(method, path, **kwargs)

        app = self.enterContext(database_application(environment=self.env, runtime=runtime,
                                model_factory=lambda model: SimpleNamespace(complete=complete)))
        task = self.register(resolved(OptimizationRequest("opt", "SRC")), configuration=config, source_details=source)
        tid, rid = task["task_id"], task["research_id"]
        with patch.object(self.client, "request", side_effect=timeout):
            app.supervisor.dispatch()
            self.assertEqual(app.supervisor.wait(tid)["status"], "unresolved")
        batch, = self.reader.batches(tid)["rows"]
        key, = batch["groups"]
        original = self.groups.read(rid, key)
        self.assertEqual(original["attempt_status"], "PROVEN_UNSENT")
        self.alphas["/alphas/SRC"]["regular"] = "rank(z)"
        app.supervisor.resume(tid, command="intent", target=original["intent_id"], **self.action(tid))
        self.assertEqual(app.supervisor.wait(tid)["status"], "unresolved")
        self.assertEqual(self.groups.read(rid, key)["attempt_id"], original["attempt_id"])
        self.assertEqual(self.posts, [])
        self.alphas["/alphas/SRC"] = dict(source, **{"is": {"sharpe": 1.1}})
        app.supervisor.resume(tid, command="intent", target=original["intent_id"], **self.action(tid))
        app.supervisor.wait(tid)
        retried = self.groups.read(rid, key)
        self.assertEqual(retried["intent_id"], original["intent_id"])
        self.assertEqual((retried["attempt_no"], retried["status"], len(self.posts)), (2, "READ_BACK", 1))

    def test_targeted_optimization(self):
        self.drive_native(False, interrupt_review=True)

    def prestudy_request(self):
        return dict(region="USA", delay=1, universe="TOP", operation_id=uuid4().hex, allow_brain_simulation=True,
                    groups=[{"dataset_id": "demo", "field_refs": [["z", fingerprint_json(self.client.data["/data-fields"][0])]]}],
                    simulation_budget_cap=1)

    def test_prestudy_uses_both_granted_slots_and_settles_original_observations(self):
        from threading import Lock
        app, _, provider = self.start_app()
        barrier, lock = Barrier(2), Lock()
        publish = DatabaseGroups.publish

        def overlap(groups, *args, **kwargs):
            barrier.wait(timeout=15)
            return publish(groups, *args, **kwargs)

        def network(method, path, **kwargs):
            with lock:
                response = self.network(method, path, **kwargs)
                if method == "POST":
                    alpha = "P" + str(len(self.posts))
                    self.alphas["/alphas/" + alpha] = dict(kwargs["json"], id=alpha, tags=[],
                                                            **{"is": {"longCount": 6, "shortCount": 0}})
                    self.reads[response.headers["Location"]] = dict(status="COMPLETE", alpha=alpha)
                return response

        self.client.request = network
        with patch.object(DatabaseGroups, "publish", overlap):
            tid = app.prestudy(dict(self.prestudy_request(), simulation_slots=2, simulation_budget_cap=2))["tasks"][0]["task_id"]
            final = app.supervisor.wait(tid)
        self.assertEqual(final["status"], "completed", final)
        self.assertEqual(len(self.posts), 2)
        self.assertEqual(self.sql("SELECT count(*) FROM ar.probe_observation WHERE account_id=%s AND status='PARTIAL'"), 2)
        self.assertEqual(self.occupied(), 0)
        provider.assert_not_called()

    def test_targeted_prestudy_consumes_only_the_original_observation(self):
        app, _, provider = self.start_app()
        def network(method, path, **kwargs):
            response = self.network(method, path, **kwargs)
            if method == "POST":
                self.alphas["/alphas/AA"] = dict(kwargs["json"], id="AA", tags=[], **{"is": {"longCount": 6, "shortCount": 0}})
            return response
        self.client.request = network
        with patch.object(DatabaseGroups, "close_probe", side_effect=TaskStorageError("DATABASE_UNAVAILABLE")):
            tid = app.prestudy(self.prestudy_request())["tasks"][0]["task_id"]
            self.assertEqual(app.supervisor.wait(tid)["status"], "unresolved")
        batch = self.reader.batches(tid)["rows"][0]
        app.supervisor.resume(tid, command="prestudy", target=self.recovery_target(tid, batch["batch_id"]),
                              **self.action(tid))
        final = app.supervisor.wait(tid)
        self.assertEqual(final["status"], "completed", final)
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(self.sql("SELECT count(*) FROM ar.probe_observation WHERE account_id=%s AND status='PARTIAL'"), 1)
        self.assertEqual(self.reader.report("reviews", task_id=tid)["rows"], [])
        outcome = self.sql("SELECT outcome FROM ar.research_batch WHERE account_id=%s AND batch_id=%s", batch["batch_id"])
        self.assertEqual([v["status"] for v in outcome["probe_results"]], ["PARTIAL"])
        provider.assert_not_called()

    def test_targeted_prestudy_does_not_create_a_missing_claim(self):
        app, _, provider = self.start_app()
        with patch.object(DatabaseGroups, "claim_probe", side_effect=TaskStorageError("DATABASE_UNAVAILABLE")):
            tid = app.prestudy(self.prestudy_request())["tasks"][0]["task_id"]
            self.assertEqual(app.supervisor.wait(tid)["status"], "unresolved")
        batch = self.reader.batches(tid)["rows"][0]
        self.assertEqual(self.reader.recovery(self.reader.inspect(tid))["recovery_actions"], [])
        with self.assertRaisesRegex(TaskStorageError, "PRECONDITION_REQUIRED"):
            app.supervisor.resume(tid, command="prestudy", target=batch["batch_id"], **self.action(tid))
        self.assertEqual(self.reader.inspect(tid)["launch_id"], batch["launch_id"])
        self.assertEqual(self.sql("SELECT count(*) FROM ar.probe_observation WHERE account_id=%s"), 0)
        self.assertEqual(self.reader.batches(tid)["rows"][0]["status"], "running")
        self.assertEqual(len(self.posts), 0)
        provider.assert_not_called()

    def test_targeted_prestudy_preserves_a_readback_when_the_next_claim_is_missing(self):
        app, _, provider = self.start_app()
        original = DatabaseGroups.claim_probe
        def interrupt_after_first(groups, *args, **kwargs):
            if self.posts:
                raise TaskStorageError("DATABASE_UNAVAILABLE")
            return original(groups, *args, **kwargs)
        def network(method, path, **kwargs):
            response = self.network(method, path, **kwargs)
            if method == "POST":
                self.alphas["/alphas/AA"] = dict(kwargs["json"], id="AA", tags=[], **{"is": {"longCount": 6, "shortCount": 0}})
            return response
        self.client.request = network
        with patch.object(DatabaseGroups, "claim_probe", interrupt_after_first):
            tid = app.prestudy({**self.prestudy_request(), "simulation_budget_cap": 2})["tasks"][0]["task_id"]
            self.assertEqual(app.supervisor.wait(tid)["status"], "unresolved")
        batch = self.reader.batches(tid)["rows"][0]
        app.supervisor.resume(tid, command="prestudy", target=self.recovery_target(tid, batch["batch_id"]),
                              **self.action(tid))
        self.assertEqual(app.supervisor.wait(tid)["status"], "unresolved")
        self.assertEqual(self.sql("SELECT count(*) FROM ar.probe_observation WHERE account_id=%s AND status='PARTIAL'"), 1)
        self.assertEqual(self.reader.batches(tid)["rows"][0]["status"], "running")
        self.assertEqual(len(self.posts), 1)
        provider.assert_not_called()

    def test_missing_remedy_is_refused_before_admission(self):
        app, config, provider = self.start_app()
        for args in ({"diagnosis_id": "missing"}, {"remedy_id": "missing"}, {"allow_remedy_round_overrun": True}):
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, "诊断、补救"):
                self.register(resolved(RegularRequest("test", "USA", mode="batch", **args)), configuration=config)
        self.assertEqual(self.reader.waiting(), [])
        self.assertEqual(len(self.posts), 0)
        provider.assert_not_called()

    def observe_other_host(self, *, pause):
        app, config, _ = self.start_app()
        queued = self.register(configuration=config)
        tid, lid = queued["task_id"], queued["launch_id"]
        observe = """import json,sys
from alpha_research.application.task_composition import open_database_tasks
from alpha_research.application.task_supervisor import TaskSupervisor
with open_database_tasks() as reader:
    waiter = TaskSupervisor(reader, None, None, None)
    print(waiter.wait(sys.argv[1], launch_id=sys.argv[2], external_timeout=0)['wait_status'], flush=True)
    print(json.dumps(waiter.wait(sys.argv[1], launch_id=sys.argv[2], external_timeout=30)))
"""
        with self.writer.runtime("external-owner"):
            app.supervisor.dispatch()
            child = subprocess.Popen([sys.executable, "-c", observe, tid, lid], stdout=subprocess.PIPE,
                                     text=True, env={**os.environ, **self.env})
            self.addCleanup(child.stdout.close)
            self.addCleanup(child.wait)
            self.addCleanup(child.kill)
            with ThreadPoolExecutor(max_workers=1) as pool:
                try:
                    first = pool.submit(child.stdout.readline).result(timeout=20)
                except TimeoutError:
                    child.kill()
                    raise
            self.assertEqual(first.strip(), "timed_out")
            self.assertIsNone(child.poll())
            self.assertEqual(self.reader.inspect(tid)["status"], "queued")
            if pause:
                self.writer.control_queue("pause", self.lease.hex)
                out, _ = child.communicate(timeout=15)
                self.assertEqual(json.loads(out)["wait_status"], "queue_paused")
        if pause:
            app.supervisor.resume_queue(uuid4().hex, self.reader.capacity()["queue_revision"])
        else:
            app.supervisor.dispatch()
            out, _ = child.communicate(timeout=30)
            observed = json.loads(out)
            self.assertEqual((observed["launch_id"], observed["status"]), (lid, "completed"))
        self.assertEqual(app.supervisor.wait(tid, launch_id=lid)["status"], "completed")
        self.assertEqual(len(self.posts), 1)

    def test_readonly_observer_in_another_process(self):
        self.observe_other_host(pause=True)

    def test_readonly_observer_sees_other_process_completion(self):
        self.observe_other_host(pause=False)

    def test_observer_distinguishes_lost_owner_and_superseded_launch(self):
        app, config, _ = self.start_app()
        queued = self.register(configuration=config)
        tid, lid = queued["task_id"], queued["launch_id"]
        with self.writer.runtime("test-runtime") as epoch:
            claimed = self.writer.claim(queued, runtime_id="test-runtime", runtime_epoch=epoch, lease=self.lease)
            running = self.writer.activate(self.writer.prepare(claimed, self.lease, process_id=101), self.lease)
            self.assertEqual(app.supervisor.wait(tid, launch_id=lid, external_timeout=0)["wait_status"], "timed_out")
        lost = app.supervisor.wait(tid, launch_id=lid, external_timeout=0)
        self.assertEqual(lost["wait_status"], "owner_exit_unconfirmed")
        self.assertEqual(self.occupied(), queued["slots"])
        with self.assertRaisesRegex(TaskStorageError, "ACCOUNT_RUNTIME_LOST"):
            self.writer.drain(running, self.lease)
        self.assertEqual(self.occupied(), queued["slots"])
        self.assertEqual(len(self.posts), 0)
