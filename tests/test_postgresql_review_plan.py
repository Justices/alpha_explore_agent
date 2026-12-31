"""Isolated PostgreSQL regressions for Dataset decisions and Workbench contracts G10–G20."""

from contextlib import redirect_stdout
from datetime import datetime, timezone
from io import StringIO
import json
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from alpha_research.agents.model_contracts import ProviderResponse
from alpha_research.application.native_research_run import NativeResearchRun
from alpha_research.application.task_composition import database_application, open_feedback_review, open_database_tasks
from alpha_research.domain.requests import RegularRequest, SuperRequest
from alpha_research.domain.task_execution import TaskStorageError
from tests.audit_case import AuditCase, goal_audit
from tests.database_case import DatabaseCase, resolved
from workbench.application.commands import WorkbenchCommands
from workbench.application.database_views import DatabaseViews


class DatasetReviewTests(DatabaseCase):
    def run_campaign(self, *, authorized, budget, interrupt=False, targeted=False, goal=None):
        runtime, config = self.production_fixture()
        self.alphas["/alphas/AA"]["is"].update(sharpe=2.1, fitness=1.4, sharpe_2y=2.0, turnover=.25,
            margin=.001, checks=[{"name": "LOW_SHARPE", "result": "PENDING"}])
        if goal:
            goal_audit(self, runtime, "REGULAR")
            self.alphas["/alphas/AA"]["is"]["checks"][0]["result"] = "PASS"
        calls = []

        def complete(invocation):
            calls.append(invocation.task)
            if invocation.task == "review_dataset_results":
                self.assertEqual(invocation.context["eligible_sources"], ["AA"])
                self.assertTrue(invocation.context["attributions"])
                return ProviderResponse.create(dict(summary="AA has positive measured fitness.", selection="AA",
                    selection_reason="Test whether reducing turnover retains the source signal."))
            if invocation.task == "optimize_alpha":
                return ProviderResponse.create(dict(hypothesis="test", rationale="synthetic", failure_criterion="test",
                    expression="z", research=self.variant()["research"], **self.optimization_experiment()))
            if invocation.task == "review_native_signal":
                return self.native_review_response(invocation)
            return self.provider(invocation)

        def transport(method, path, **kwargs):
            if method == "POST" and self.posts:
                self.reads["/simulations/group2"] = {"status": "COMPLETE", "alpha": "BB"}
                metrics = dict(self.alphas["/alphas/AA"]["is"], margin=.0011) if goal else {"checks": []}
                self.alphas["/alphas/BB"] = dict(kwargs["json"], id="BB", tags=[], **{"is": metrics})
            return self.network(method, path, **kwargs)

        self.client.request = transport
        app = self.enterContext(database_application(environment=self.env, runtime=runtime,
            model_factory=lambda model: SimpleNamespace(complete=complete)))
        queued = self.register(resolved(RegularRequest("Check turnover", "USA", universe="TOP", max_batches=1,
            max_simulations=budget, optimize_selected=authorized, goal_criteria=goal)), configuration=config)
        tid = queued["task_id"]
        if interrupt == "before_review":
            from alpha_research.application.regular_research_run import RegularResearchRun

            with patch.object(RegularResearchRun, "review_dataset", side_effect=TaskStorageError("DATABASE_UNAVAILABLE")):
                app.supervisor.dispatch()
                interrupted = app.supervisor.wait(tid)
            self.assertEqual(interrupted["status"], "unresolved", interrupted)
            self.assertTrue(any(ref.startswith("dataset:") for ref in interrupted["obligation_refs"]))
            self.assertEqual(interrupted["research_stop"]["reason_code"], "GOAL_REACHED")
            self.assertNotIn("review_dataset_results", calls)
            app.supervisor.resume(tid, command="resume", **self.action(tid))
        elif interrupt == "before_send":
            from alpha_research.integrations.brain.runtime.database_groups import DatabaseGroups

            prepare = DatabaseGroups.prepare

            def interrupt_child(groups, grant, batch, packet):
                if packet["kind"] == "optimization":
                    raise TaskStorageError("DATABASE_UNAVAILABLE")
                return prepare(groups, grant, batch, packet)

            with patch.object(DatabaseGroups, "prepare", interrupt_child):
                app.supervisor.dispatch()
                self.assertEqual(app.supervisor.wait(tid)["status"], "unresolved")
            self.assertEqual(len(self.posts), 1)
            self.assertEqual(self.sql("SELECT status FROM ar.simulation_intent WHERE account_id=%s "
                                      "AND kind='optimization'"), "PUBLISHED")
            previous = self.alphas["/alphas/AA"]["regular"]
            self.alphas["/alphas/AA"]["regular"] = "changed"
            before = list(calls)
            app.supervisor.resume(tid, command="resume", **self.action(tid))
            self.assertEqual(app.supervisor.wait(tid)["status"], "unresolved")
            self.assertEqual((len(self.posts), calls), (1, before))
            self.alphas["/alphas/AA"]["regular"] = previous
            self.alphas["/alphas/AA"]["is"]["turnover"] = .24
            app.supervisor.resume(tid, command="resume", **self.action(tid))
        elif interrupt:
            with patch.object(NativeResearchRun, "finish_native", side_effect=RuntimeError("interrupted after child readback")):
                app.supervisor.dispatch()
                self.assertEqual(app.supervisor.wait(tid)["status"], "unresolved")
            self.assertEqual(len(self.posts), 2)
            if targeted:
                targets = self.reader.recovery(self.reader.inspect(tid))["targets"]
                pending, = [t for t in targets if t.get("parent_research_id")]
                self.assertEqual(pending["status"], "READ_BACK")
                before = list(calls), list(self.posts)
                app.supervisor.resume(tid, command="batch", target=self.recovery_target(tid, pending["batch_id"]),
                                      **self.action(tid))
                self.assertEqual(app.supervisor.wait(tid)["status"], "completed")
                self.assertEqual((calls, self.posts), before)
            else:
                app.supervisor.resume(tid, command="resume", **self.action(tid))
        else:
            app.supervisor.dispatch()
        receipt = app.supervisor.wait(tid)
        self.assertEqual(receipt["status"], "completed", receipt)
        if interrupt == "before_review":
            self.assertEqual(receipt["research_stop"], interrupted["research_stop"])
            self.assertNotEqual(receipt["launch_id"], interrupted["launch_id"])
        self.assertEqual(calls.count("review_dataset_results"), 1)
        views = DatabaseViews(SimpleNamespace(reader=self.reader))
        campaign, = views.history("/api/campaigns", {"task_id": tid})["items"]
        self.assertFalse(views.history("/api/campaigns", {"owner": "unassigned"})["items"])
        query = {"id": campaign["research_id"], "task_id": tid}
        selected, = views.query("/api/campaign-detail", dict(query, view="selected_datasets"))["items"]
        self.assertFalse(views.query("/api/campaign-detail", dict(query, view="unselected_datasets"))["items"])
        coverage, = views.query("/api/campaign-detail", dict(query, view="combinations"))["items"]
        self.assertEqual((coverage["dataset_id"], coverage["universe"], coverage["status"]), ("demo", "TOP", "settled"))
        if goal:
            detail = views.detail(tid, "detail")
            progress = detail["goal_progress"]
            self.assertEqual(progress["status"], "met", progress)
            self.assertEqual(detail["research_stop"]["evidence_refs"], progress["evidence_refs"])
            self.assertEqual(detail["research_stop"]["reason_code"], "GOAL_REACHED")
        else:
            evaluations = views.results("/api/evaluations", {"task_id": tid, "kind": "candidate"})["rows"]
            self.assertIn(("AA", "EVALUATION_PENDING"), [(e["alpha_id"], e["candidate_status"]) for e in evaluations])
            unresolved = views.query("/api/campaign-detail", dict(query, view="unresolved"))["items"]
            self.assertEqual(len(unresolved), 1, unresolved)
            pending = unresolved[0]
            self.assertEqual((pending["kind"], pending["alpha_id"], pending["reason"]),
                             ("qualification", "AA", "CANDIDATE_EVIDENCE_PENDING"))
        self.assertEqual(selected["alpha_id"], "AA")
        summary = views.query("/api/research-summary", query)
        review, = summary["dataset_reviews"]
        self.assertEqual(review["selection"]["batch_id"], summary["research_attempts"][0]["batch_id"])
        self.assertEqual(review["review_id"], selected["review_id"])
        self.assertEqual(calls.count("optimize_alpha"), len(self.posts)-1)
        return tid, review

    def test_goal_still_reviews_due_dataset_without_opening_selected_branch(self):
        tid, review = self.run_campaign(authorized=True, budget=3, interrupt="before_review",
                                        goal=dict(qualification="CANDIDATE", count=1))
        self.assertEqual((len(self.posts), review["branch"]), (1, "goal_reached"))
        self.assertEqual(self.reader.detail(tid)["research_stop"]["charged"], 1)

    def test_opted_in_campaign_counts_child_only_after_verified_source_check(self):
        goal = dict(qualification="CANDIDATE", count=1, margin_gt_bp=10, include_optimizations=True)
        tid, review = self.run_campaign(authorized=True, budget=3, goal=goal)
        self.assertEqual((len(self.posts), review["branch"]), (2, "authorized"))
        stop = self.reader.detail(tid)["research_stop"]
        self.assertEqual([v["alpha_id"] for v in stop["evidence_refs"]], ["BB"])
        self.assertTrue(stop["position"].startswith("child:"))

    def test_selection_without_permission_does_not_launch_optimization(self):
        _, review = self.run_campaign(authorized=False, budget=2)
        self.assertEqual((len(self.posts), review["branch"]), (1, "not_authorized"))

    def test_selection_respects_exhausted_task_budget(self):
        _, review = self.run_campaign(authorized=True, budget=1)
        self.assertEqual((len(self.posts), review["branch"]), (1, "budget_exhausted"))

    def test_published_child_rechecks_the_source_before_sending_the_original_group(self):
        _, review = self.run_campaign(authorized=True, budget=2, interrupt="before_send")
        self.assertEqual((len(self.posts), review["child_status"]), (2, "completed"))
        self.assertEqual(self.sql("SELECT count(*) FROM ar.optimization_branch WHERE account_id=%s"), 1)

    def test_targeted_child_does_not_reopen_selection_or_generate(self):
        _, review = self.run_campaign(authorized=True, budget=2, interrupt=True, targeted=True)
        self.assertEqual(review["child_status"], "completed")
        self.assertEqual(self.sql("SELECT count(*) FROM ar.optimization_branch WHERE account_id=%s"), 1)

    def test_resume_child_readback_and_review_both_feedback_sources(self):
        tid, review = self.run_campaign(authorized=True, budget=2, interrupt=True)
        self.assertEqual((review["child_status"], len(self.posts)), ("completed", 2))
        self.assertEqual(self.sql("SELECT count(*) FROM ar.optimization_branch WHERE account_id=%s"), 1)
        inbox = self.enterContext(open_feedback_review(environment=self.env))
        rows, cursor = [], None
        while True:
            page = inbox.inbox(cursor, limit=1)
            rows.extend(page["items"])
            cursor = page["next_cursor"]
            if cursor is None:
                break
        self.assertEqual({row["source"] for row in rows}, {"regular", "native"})
        self.assertEqual(len({row["items"][0]["sha256"] for row in rows}), len(rows))
        from contextlib import closing
        from alpha_research.application.database import database_scope
        from alpha_research.application.research_knowledge import ResearchKnowledge
        from alpha_research.domain.task_execution import current_revision
        from alpha_research.knowledge.feedback_hints import FeedbackHints
        from alpha_research.state.postgresql.knowledge import KnowledgeStore
        from alpha_research.state.postgresql.profiles import ProfileStore
        from workbench.application.database import DatabaseWorkbench

        self.env.update(ALPHA_RESEARCH_DB_CLEANUP_DSN=self.dsn + " user=task_cleanup")
        database = self.enterContext(closing(DatabaseWorkbench(self.env)))
        commands = WorkbenchCommands(SimpleNamespace(arguments=[], database=database))
        regular = {r["items"][0]["proposal"]["kind"]: r for r in rows if r["source"] == "regular"}
        self.assertEqual(set(regular), {"research_feedback", "data_feedback"})
        self.assertEqual(len([r for r in rows if r["source"] == "regular"]), 2)
        with patch.dict("os.environ", self.env):
            for row in (next(r for r in rows if r["source"] == "native"), regular["data_feedback"]):
                source = row["source"]
                item = row["items"][0]
                args = dict(source=source, result_id=row["result_id"], batch_ref=row["batch_ref"],
                            task_id=tid, sha256=item["sha256"], review_note="Synthetic original reviewed.")
                self.assertEqual(commands.feedback(dict(args, action="preview"))[1]["proposal_sha256"], item["sha256"])
                with self.assertRaises((TaskStorageError, ValueError)):
                    commands.feedback(dict(args, action="accept", task_id=uuid4().hex))
                self.assertEqual(commands.feedback(dict(args, action="accept")), commands.feedback(dict(args, action="accept")))
                with self.assertRaises((TaskStorageError, ValueError)):
                    commands.feedback(dict(args, action="disposition", decision="REJECTED"))
                with self.assertRaises((TaskStorageError, ValueError)):
                    commands.feedback(dict(args, action="publish"))
            row = regular["research_feedback"]
            item = row["items"][0]
            original = item["proposal"]
            self.assertTrue(item["publication"]["can_publish"])
            self.assertEqual(original["field_ids"], ["z"])
            self.assertTrue(original["source"]["review_id"])
            self.assertEqual(original["observation"]["qualification"], "evaluated_snapshot")
            args = dict(source="regular", task_id=tid, batch_ref=row["batch_ref"],
                        sha256=item["sha256"], review_note="Original IS evidence checked.")
            commands.feedback(dict(args, action="disposition", decision="NEEDS_EVIDENCE"))
            self.assertEqual(self.sql("SELECT count(*) FROM ar.data_profile WHERE account_id=%s "
                                      "AND kind IN ('data_feedback','research_feedback')"), 0)
            published = commands.feedback(dict(args, action="publish"))
            self.assertEqual(published[1]["status"], "PUBLISHED")
            self.assertEqual(commands.feedback(dict(args, action="publish")), published)
            with self.assertRaises((TaskStorageError, ValueError)):
                commands.feedback(dict(args, action="publish", review_note="Changed approval"))
        self.assertEqual(self.sql("SELECT count(*) FROM ar.data_profile p JOIN ar.profile_publication a "
                                  "USING(account_id,profile_id) WHERE p.account_id=%s AND p.entity_id=%s "
                                  "AND a.mode='MANUAL' AND a.decision='PUBLISHED'", item["sha256"]), 1)
        with database_scope(self.env) as db:
            with ProfileStore(db.role("PROFILE"), db.binding).planning(uuid4().hex) as planning:
                partition = planning.fields(original["scope"], original["dataset_id"])
            store = KnowledgeStore(db.role("TASK_READ"), db.binding)
            projection = ResearchKnowledge(store).capture_profiles(
                scope=original["scope"], dataset_id=original["dataset_id"], fields=partition["rows"],
                profiles={"z": {"evidence": dict(partition["evidence"], retained=True)}})
            self.assertEqual(projection["sources"]["feedback"], "AVAILABLE", projection)
            hint, = projection["items"]
            self.assertEqual(hint["id"], item["sha256"])
            self.assertNotEqual(hint["sha256"], hint["id"])
            self.assertEqual(hint["metrics"], original["observation"]["metrics"])
            self.assertEqual(hint["qualification_status_at_record"], "EVALUATION_PENDING")
            self.assertFalse(hint["qualification_authority"])
            self.assertFalse(hint["causal_effect_proven"])
            hints = FeedbackHints(store)
            self.assertFalse(hints.read(partition, "research_feedback", field_ids={"a"})["items"])
            changed = dict(partition, rows=[{"id": "z", "type": "VECTOR"}])
            self.assertFalse(hints.read(changed, "research_feedback")["items"])
            stale = dict(partition, snapshot_sha256="0" * 64)
            self.assertEqual(store.feedback(stale, "research_feedback")["items"][0]["status"], "STALE")
            self.assertFalse(hints.read(stale, "research_feedback")["items"])
            revision = current_revision(self.reader.inspect(tid))
            database.remove({k: v for k, v in revision.items() if k != "session_revision"} | {"confirm": True})
            self.assertFalse(store.feedback(partition, "research_feedback")["items"])


class AttributionQueryTests(DatabaseCase):
    def projections(self, expected):
        from alpha_research.cli import main

        tid, bid = self.task["task_id"], self.batch["batch_id"]
        views = DatabaseViews(SimpleNamespace(reader=self.reader))
        with patch.dict("os.environ", self.env):
            for args in (["--task-id", tid, "--batches"], ["--report", "batches"]):
                captured = StringIO()
                with redirect_stdout(captured):
                    self.assertEqual(main(["db-task", *args]), 0)
                rows = json.loads(captured.getvalue())["rows"]
                projected = rows[0].get("attrs", rows[0])
                self.assertEqual((projected["batch_id"], projected["attribution"]), (bid, expected))
        query = dict(id=self.task["research_id"], task_id=tid)
        observed = (views.query("/api/tasks/" + tid + "/detail", {})["batches"],
                    views.query("/api/campaign-detail", dict(query, view="batches"))["items"],
                    views.query("/api/research-summary", query)["research_attempts"])
        for rows in observed:
            self.assertEqual((rows[0]["batch_id"], rows[0]["attribution"]), (bid, expected))

    def two_readbacks(self):
        self.additional_groups = {"two": "z"}
        grant, first = self.charged()
        self.projections(None)
        second = self.groups.publish(grant, self.batch, group_key="two", settings=self.settings, variants=[self.variant("z")])
        second = self.groups.charge(grant, self.batch, self.groups.prepare(grant, self.batch, second))
        for key, packet, alpha, location in (("one", first, "AA", "one"), ("two", second, "BB", "group2")):
            self.groups.submit(grant, packet)
            self.reads["/simulations/" + location] = {"status": "COMPLETE", "alpha": alpha}
            self.alphas["/alphas/" + alpha] = {**self.posts[-1], "id": alpha, "tags": [], "is": {"sharpe": 1.25}}
            self.groups.reconcile(grant.research_id, key)
            self.groups.verify_tags(grant, key)
        closed = self.schedule.complete(grant, self.batch, cursor=2, report=dict(generation_complete=True,
            generation_outcome="admitted_families"))
        self.projections("pending")
        return grant, closed

    def settle_part(self, grant, closed, part, *, error=False):
        from alpha_research.agents.decisions import DecisionRequest

        request = DecisionRequest.create("attribute_results", {"part": part["manifest"]}, identity=self.decision.identity)
        ticket = self.model.reserve(grant, closed, request, position=part["position_key"])
        if error:
            self.model.settle(ticket, error_code="provider_failure")
        else:
            self.model.settle(ticket, response=ProviderResponse.create({"summary": "Measured in original group."}))
            self.model.adopt_attribution(ticket)

    def test_attribution_changes_without_rewriting_snapshot_and_selection_keeps_other_reason(self):
        from alpha_research.agents.decisions import DecisionRequest

        grant, closed = self.two_readbacks()
        for part, state in zip(self.schedule.attributions(grant, closed), ("partial", "complete"), strict=True):
            self.settle_part(grant, closed, part)
            self.projections(state)
        scope = self.schedule.complete_scope(grant, closed)
        chosen, other = scope["context"]["sources"]
        review = DecisionRequest.create("review_dataset_results", scope["context"], identity=self.decision.identity)
        ticket = self.model.reserve(grant, dict(closed, batch_id=None), review, position=scope["position"])
        reason = "The second signal has no independently specified improvement."
        self.model.settle(ticket, response=ProviderResponse.create(dict(summary="Two measured sources.",
            selection=chosen["result_id"], selection_reason="Test turnover at the first source's measured Sharpe.",
            unselected_reasons={other["result_id"]: reason})))
        saved = self.schedule.dataset_selection(grant, closed)["decision"]
        self.assertEqual(saved["selection"]["result_id"], chosen["result_id"])
        self.assertEqual([(r["result_id"], r["reason"]) for r in saved["unselected"]], [(other["result_id"], reason)])
        self.assertEqual(self.reader.batches(self.task["task_id"])["rows"][0]["attribution_snapshot"], "pending")

    def test_unresolved_attribution_is_visible_on_every_read_path(self):
        grant, closed = self.two_readbacks()
        self.settle_part(grant, closed, self.schedule.attributions(grant, closed)[0], error=True)
        self.projections("unresolved")


class AssessmentBrowserTests(AuditCase):
    def views(self):
        return DatabaseViews(SimpleNamespace(reader=self.reader))

    def test_alpha_filter_and_comparison_use_the_full_database_inventory(self):
        self.children(first="COMPLETE", second="COMPLETE")
        for alpha, sharpe in (("A", 1.0), ("Z", 2.1)):
            self.alphas["/alphas/" + alpha]["is"] = dict(
                sharpe=sharpe, fitness=1.4, sharpe_2y=2.0, turnover=.25,
                margin=.001, checks=[{"name": "LOW_SHARPE", "result": "PASS"}])
        self.again()
        record = self.groups.verify_tags(self.grant, "one")
        self.env["ALPHA_RESEARCH_DB_REVIEW_DSN"] = self.dsn + " user=task_review"
        self.review = self.open_review()
        for ordinal, detail in enumerate(record["readback"]["details"], 1):
            self.record = record
            self.detail = self.alphas["/alphas/" + detail["id"]]
            rid = uuid4()
            basis = self.review.basis(record, ordinal, review_id=rid)["basis"]
            evidence = self.evidence(review_id=rid, ordinal=ordinal, alpha_id=detail["id"], evidence_refs={
                "started_at": datetime.now(timezone.utc).isoformat(),
                "checked_at": datetime.now(timezone.utc).isoformat(),
                "local_self_correlation": self.local()})
            self.review.assess(record, ordinal, evidence, review_id=rid, basis=basis)
        views = self.views()
        first = views.alpha_report({"page_size": 1})
        second = views.alpha_report({"page_size": 1, "page": 2})
        self.assertEqual(first["total"], 2)
        self.assertEqual([r["alpha_id"] for r in first["items"] + second["items"]], ["A", "Z"])
        filtered = views.alpha_report({"page_size": 1, "minSharpe": "2"})
        self.assertEqual((filtered["total"], filtered["items"][0]["alpha_id"]), (1, "Z"))
        options = filtered["options"]
        self.assertEqual(options["regions"], ["USA"])
        self.assertEqual(options["workflows"], ["regular"])
        self.assertEqual(options["metrics"], sorted(set(options["metrics"])))
        self.assertIn("turnover", options["metrics"])
        self.assertNotIn("drawdown", options["metrics"])
        selected = views.alpha_report({
            "region": "USA", "workflow": "regular", "q": "z",
            "minFitness": "1.4", "maxTurnover": "0.25", "metric": "sharpe",
            "minMetric": "2.1", "maxMetric": "2.1",
        })
        self.assertEqual([row["alpha_id"] for row in selected["items"]], ["Z"])
        for filters in ({"maxTurnover": "0"}, {"maxDrawdown": "0.3"}, {"metric": "coverage", "minMetric": "0"}):
            with self.subTest(filters=filters):
                self.assertEqual(views.alpha_report(filters)["total"], 0)
        with self.assertRaises(ValueError):
            views.alpha_report({"metric": "coverage", "minMetric": "not-a-number"})
        self.assertEqual([r["alpha_id"] for r in views.alpha_report({}, ["A", "Z"])["items"]], ["A", "Z"])

    def test_browser_excludes_mock_sources_and_rejects_conflicting_review_identity(self):
        from psycopg.errors import InsufficientPrivilege
        from scripts.install_postgresql import CATALOG_ROLES, TASK_ROLES

        self.observed()
        checked = {"checked_at": datetime.now(timezone.utc).isoformat(), "local_self_correlation": self.local()}
        rid = uuid4()
        first = self.assess(review_id=rid, evidence_refs=checked)
        self.assertEqual(self.assess(review_id=rid, evidence_refs=checked), first)
        with self.assertRaises(TaskStorageError):
            self.assess(review_id=rid, correlations={"prod": .98, "self": .3}, evidence_refs=checked)
        with self.assertRaises(TaskStorageError):
            self.assess(source_ref="unrelated", evidence_refs=checked)
        views = self.views()
        self.assertEqual(views.alpha_report({})["total"], 1)
        self.assertEqual(views.alpha_report({})["items"][0]["review_id"], first["review_id"])
        editable = self.admin.execute("""
            SELECT login, field FROM unnest(%s::text[]) AS roles(login)
            CROSS JOIN unnest(ARRAY['account_id','origin','account_namespace','source_type']) AS fields(field)
            WHERE has_column_privilege(login::name, 'ar.platform_account', field, 'UPDATE')
        """, (list(CATALOG_ROLES + TASK_ROLES),)).fetchall()
        self.assertEqual(editable, [])
        for source in ("OFFLINE_DOMAIN_MOCK", "SYNTHETIC"):
            with self.assertRaises(InsufficientPrivilege), self.admin.transaction():
                self.admin.execute("SET LOCAL ROLE task_supervisor")
                self.admin.execute("UPDATE ar.platform_account SET source_type=%s WHERE account_id=%s",
                                   (source, self.account))
            self.admin.execute("""INSERT INTO ar.platform_account(account_id,origin,account_namespace,source_type)
                VALUES(%s,%s,%s,%s)""", (uuid4(), self.client.base_url, self.namespace, source))
            with open_database_tasks(environment=dict(self.env, ALPHA_RESEARCH_DB_SOURCE=source)) as reader:
                isolated = DatabaseViews(SimpleNamespace(reader=reader))
                self.assertEqual(isolated.alpha_report({})["total"], 0)
                self.assertEqual(isolated.alpha_report({"task_id": self.task["task_id"]}, ["AA"])["total"], 0)
                with self.assertRaises(TaskStorageError):
                    reader.inspect(self.task["task_id"])
        self.assertEqual(views.alpha_report({})["total"], 1)

    def test_saved_checks_in_worker_and_browser_follow_policy_and_latest_audit(self):
        self.observed()
        checked = {"checked_at": datetime.now(timezone.utc).isoformat(), "local_self_correlation": self.local()}
        first = self.assess(evidence_refs=checked)
        self.assertEqual(self.review.current()[0]["candidate_status"], "CANDIDATE")
        views = self.views()
        query = dict(task_id=self.task["task_id"], q="AA", ids='["AA","OTHER"]')
        entry = views.results("/api/alpha-results", query)["items"][0]["entry"]
        self.assertEqual((entry["review_id"], entry["candidate_status"]), (first["review_id"], "CANDIDATE"))
        self.assertEqual(self.open_review(self_corr_max=.25).current()[0]["candidate_status"], "POLICY_STALE")
        self.assertEqual(views.results("/api/alpha-results", dict(query, task_id=uuid4().hex))["total"], 0)
        with self.assertRaises(ValueError):
            views.results("/api/alpha-results", dict(query, unexpected=1))
        with self.assertRaisesRegex(TaskStorageError, "OPERATION_CONFLICT"):
            self.assess(evidence_refs=dict(checked, checked_at="2000-01-01T00:00:00+00:00"))
        self.assertEqual(self.review.current()[0]["review_id"], first["review_id"])
        self.assess(correlations={"prod": .98, "self": .3}, checked=True)
        latest = views.results("/api/alpha-results", query)["items"][0]["entry"]
        self.assertEqual((latest["recorded_candidate"], latest["candidate_status"]), ("CORR_REJECTED", "CORR_REJECTED"))
        self.assertEqual(views.status("overview")["global_alpha_pool"]["candidate_count"], 0)

    def test_task_history_cannot_reinstate_an_older_passing_review_of_the_same_alpha(self):
        catalog_transport = self.client.request
        variant = self.variant

        def earlier_signal(expression="rank(rank(z))"):
            return variant(expression)

        # Two different admissible requests produce the same Alpha ID in this controlled history.
        with patch.object(self, "variant", new=earlier_signal):
            self.observed(finish=True)
        first = self.assess(evidence_refs={"checked_at": datetime.now(timezone.utc).isoformat(),
                                           "local_self_correlation": self.local()})
        original = self.task["task_id"]
        self.client.request = catalog_transport
        transport = self.network

        def next_simulation(method, path, **options):
            response = transport(method, path, **options)
            if method == "POST":
                location = "/simulations/second-task"
                self.reads[location] = self.reads["/simulations/one"]
                response.headers["Location"] = location
            return response

        with patch.object(self, "network", side_effect=next_simulation):
            self.drive_native(False)
        views = self.views()
        historical, = views.alpha_report({"task_id": original}, ["AA"])["items"]
        latest, = views.alpha_report({}, ["AA"])["items"]
        self.assertEqual((historical["review_id"], historical["recorded_candidate"]), (first["review_id"], "CANDIDATE"))
        self.assertEqual(historical["candidate_status"], "SUPERSEDED")
        self.assertEqual(historical["current_review_id"], latest["review_id"])
        self.assertNotEqual(first["review_id"], latest["review_id"])
        self.assertEqual(views.alpha_report({"task_id": original, "qualification": "candidate"})["total"], 0)
        # Keep the newest review as the head even after its own research becomes hidden.
        self.admin.execute(
            "UPDATE ar.research_run SET deleted_at=now(), deleted_revision=revision, deletion_reason='user_confirmed' "
            "WHERE account_id=%s AND task_id<>%s AND parent_research_id IS NULL",
            (self.account, original),
        )
        self.assertEqual(self.open_review().current(), [])
        self.assertEqual(views.alpha_report({"task_id": original, "qualification": "candidate"})["total"], 0)

    def test_review_order_including_ties_zero_and_missing_correlations(self):
        self.observed()
        for prod in (None, .6, 0, .6):
            self.assess(correlations={"prod": prod, "self": .1})
        views = self.views()
        for direction, expected in (("asc", [0, .6, .6, None]), ("desc", [.6, .6, 0, None])):
            options = dict(task_id=self.task["task_id"], kind="candidate", sort="prod", direction=direction, page_size=2)
            rows = [row for page in (1, 2) for row in views.results("/api/evaluations", dict(options, page=page))["rows"]]
            self.assertEqual([row["prod"] for row in rows], expected)
            tied = [row["id"] for row in rows if row["prod"] == .6]
            self.assertEqual(tied, sorted(tied))


class BatchPageTests(DatabaseCase):
    def test_filter_order_count_and_boundaries_after_five_hundred_batches(self):
        from alpha_research.domain.operations.schedule import reserve_regular
        from alpha_research.state.postgresql.task_session import worker_identity
        from tests.postgresql_instance import fixture_records

        self.seed(datasets=tuple(f"ds{n:03}" for n in range(501)))
        task, grant = self.start(self.register())
        self.schedule.freeze_scope(grant)
        other = self.register(resolved(SuperRequest("different task", "USA")))
        view = DatabaseViews(SimpleNamespace(reader=self.reader))
        rid = self.reader.inspect(task["task_id"])["research_id"]
        opts = dict(task_id=task["task_id"], page_size=100, direction="asc")
        worker = worker_identity(grant)
        previous = 0
        for count in (0, 100, 101, 500, 501):
            if count > previous:
                with self.admin.transaction():
                    records = fixture_records(self.admin, self.account, self.project)
                    for index in range(previous + 1, count + 1):
                        reserve_regular(records, worker, f"page-{index:03}", True, None)
            first = view.browse("batches", opts, ref=rid)
            last = view.browse("batches", dict(opts, page=999), ref=rid)
            self.assertEqual(first["total"], count)
            self.assertEqual(last["page"], max(1, (count+99)//100))
            if count:
                self.assertEqual((first["items"][0]["ordinal"], last["items"][-1]["ordinal"]), (1, count))
            previous = count
        self.assertEqual(view.browse("batches", dict(opts, direction="desc"), ref=rid)["items"][0]["ordinal"], 501)
        self.assertEqual(view.browse("batches", dict(opts, q="page-501"), ref=rid)["total"], 1)
        with self.assertRaises(TaskStorageError):
            view.browse("batches", dict(opts, task_id=other["task_id"]), ref=rid)
