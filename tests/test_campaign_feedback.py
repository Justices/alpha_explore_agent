"""Regression contracts for campaign feedback."""

from types import SimpleNamespace
from unittest.mock import patch

from alpha_research.agents.model_contracts import ProviderResponse
from alpha_research.application.task_composition import database_application
from alpha_research.domain.requests import RegularRequest
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.state.postgresql.batches import ResearchBatchStore
from tests.campaign_case import CampaignCase
from tests.database_case import resolved


class CampaignFeedbackTests(CampaignCase):
    def test_progress_lists_batch_refs_without_claiming_final_review(self):
        rows=[dict(batch_id=str(i),proofs=[i],status="completed") for i in range(3)]
        summary=self.progress(recent=rows)
        self.assertEqual(summary["completed_batch_refs"],["0","1","2"])
        self.assertFalse(summary["final_dataset_review"])

    def test_verified_feedback_survives_recovery_and_repeated_proposals_do_not_consume_reviews_or_posts(self):
        self._check_interrupted_feedback("campaign")

    def test_interrupted_case_cannot_acquire_campaign_resume_permission(self):
        self._check_interrupted_feedback("case")

    def _check_interrupted_feedback(self, mode):
        runtime, config = self.production_fixture()
        self.alphas["/alphas/AA"]["is"].update(sharpe=.47, fitness=.34, margin=.0006,
            checks=[{"name": "LOW_SHARPE", "result": "FAIL"}])
        self.reads["/simulations/group2"] = {"status": "COMPLETE", "alpha": "BB"}
        self.alphas["/alphas/BB"] = dict(self.alphas["/alphas/AA"], id="BB", regular="z", tags=[])
        calls = []

        def complete(invocation):
            calls.append(invocation)
            if invocation.task == "review_dataset_results":
                return ProviderResponse.create(dict(selection=None, summary="Failed observations",
                                                    selection_reason="No optimization hypothesis."))
            if invocation.task == "attribute_results":
                member, = invocation.context["part"]["members"]
                return ProviderResponse.create({"summary": "Weak in sample", "findings": [
                    {"alpha_id": member["alpha_id"], "classification": "refutation", "reason": "Failed test"}]})
            if invocation.task == "construct_batch" and invocation.context.get("prior_campaign_findings"):
                proposal = self.provider(invocation).decision
                proposal["variants"].extend([{"expression": "z", "reason": "AA lost scale information"},
                                             {"expression": " z ", "reason": "repeat in same plan"}])
                return ProviderResponse.create(proposal)
            return self.provider(invocation)

        app = self.enterContext(database_application(environment=self.env, runtime=runtime,
            model_factory=lambda model: SimpleNamespace(complete=complete)))
        request = RegularRequest("Does ranking lose information?", "USA", universe="TOP", max_batches=2,
                                 mode=mode, dataset_ids=("demo",), max_simulations=2)
        tid = self.register(resolved(request), configuration=config)["task_id"]
        save = ResearchBatchStore.generation_progress

        def interrupt(store, grant, batch, **kwargs):
            if batch["attempt_no"] == 2 and kwargs.get("offset") == 0:
                raise TaskStorageError("DATABASE_UNAVAILABLE")
            return save(store, grant, batch, **kwargs)

        with patch.object(ResearchBatchStore, "generation_progress", interrupt):
            app.supervisor.dispatch()
            self.assertEqual(app.supervisor.wait(tid)["status"], "unresolved")
        self.assertEqual(len(self.posts), 1)
        if mode == "case":
            before = len(calls)
            with self.assertRaisesRegex(TaskStorageError, "TASK_REJECTED"):
                app.supervisor.resume(tid, command="resume", **self.action(tid))
            self.assertEqual((len(calls), len(self.posts)), (before, 1))
            return
        app.supervisor.resume(tid, command="resume", **self.action(tid))
        receipt = app.supervisor.wait(tid)
        self.assertEqual(receipt["status"], "completed", receipt)
        self.assertEqual([post["regular"] for post in self.posts], ["rank(z)", "z"])
        self.assertEqual([call.task for call in calls],
                         ["construct_batch", "review_signal_expressions", "attribute_results"] * 2 + ["review_dataset_results"])
        self.assertEqual(calls[-1].context["eligible_sources"], ["AA", "BB"])
        first, second = self.reader.batches(tid)["rows"]
        self.assertEqual([first["attribution"], second["attribution"]], ["complete", "complete"])
        self.assertEqual([first["dataset_ready"], second["dataset_ready"]], [False, True])
        context = calls[2].context
        self.assertEqual(context["objective"], request.objective)
        row, = context["observations"]
        self.assertEqual((row["alpha_id"], row["expression"], row["fields"]), ("AA", "rank(z)", ["z"]))
        self.assertEqual(row["failure_criterion"], "synthetic")
        self.assertIn("test", row["hypothesis"])
        self.assertEqual(row["metrics"], {"sharpe": .47, "fitness": .34, "margin": .0006})
        self.assertEqual(row["checks"]["exceptions"], [{"name": "LOW_SHARPE", "result": "FAIL"}])
        self.assertNotIn("prior_campaign_findings", calls[0].context)
        self.assertNotIn("prior_campaign_findings", calls[4].context)
        history = calls[3].context["prior_campaign_findings"]
        self.assertEqual(history["batch_id"], first["batch_id"])
        self.assertFalse(history["qualification_authority"])
        previous, = history["observations"]
        self.assertEqual(previous["attribution_call_id"], calls[2].call_id)
        self.assertEqual(previous["receipt_sha256"], context["receipt_sha256"])
        self.assertEqual(previous["model_interpretation"], "refutation")
        self.assertEqual(previous["research_focus"], "investigate_failed_checks")
        self.assertEqual([v["expression"] for v in calls[4].context["variants"]], ["z"])
        rejected = self.sql("SELECT ar.evidence_json(account_id,evidence_id)->'unselected' FROM ar.research_evidence "
                            "WHERE account_id=%s AND owner_id=%s AND kind='generation_segment'", second["batch_id"])
        self.assertEqual([r["expressions"] for r in rejected if r["reason"] == "duplicate_request"],
                         [["rank(z)"], [" z "]])

    def test_confirmed_anchors_are_scope_bound_and_summary_counts_each_observation(self):
        self.open_first()
        self.assertEqual(self.sql("SELECT array_agg(member_key ORDER BY member_pos) FROM ar.evidence_member WHERE account_id=%s AND evidence_id=%s",self.batch["pool_id"]),["a","z"])

    def test_failed_attempts_count_against_one_dataset_limit(self):
        rows = self.rotations(("demo",), 2)
        self.assertEqual(len(rows), 2)
        self.assertEqual([r["round_no"] for r in rows], [1, 2])
        self.assertEqual([r["status"] for r in self.page()["rows"]], ["failed", "failed"])
