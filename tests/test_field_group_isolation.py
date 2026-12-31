"""Regression contracts for field group isolation."""

from unittest.mock import patch
from uuid import uuid4

import requests

from alpha_research.application.regular_research_run import RegularResearchRun
from alpha_research.application.simulation_execution import SimulationResults, SimulationSubmission
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.integrations.brain.common import PlatformError
from alpha_research.simulation.settings import simulation_payload
from tests.campaign_case import CampaignCase


class FieldGroupIsolationTests(CampaignCase):
    def run_plan(self, *, resume):
        inputs = dict(slots=self.task["slots"], expression_limit=None, request={},
                      business_research_id=self.task["business_research_id"])
        results = SimulationResults(read=self.groups.read, context=self.groups.context,
                                    reconcile=self.groups.reconcile, verify_tags=self.groups.verify_tags,
                                    check_stop=lambda: False, wait_seconds=0)
        submission = SimulationSubmission(self.groups, check_stop=lambda: False, collect=results.collect,
                                          pending_groups=lambda: self.reader.inspect(self.grant.task_id)["pending_groups"])
        run = RegularResearchRun(self.grant, inputs, {}, catalog=None, schedule=self.schedule, results=results,
                                 assess=self.fail, check_stop=lambda: False, submission=submission, evaluate=self.fail)
        if resume:
            batch, = self.page()["rows"]
            run.resume_regular(batch)
        else:
            run.execute_plan(self.batch, None)

    def test_resume_unknown_group_runs_saved_unsubmitted_sibling_once(self):
        self.additional_groups = {"other": "z"}
        original = self.blocked()
        ready = self.stage("z", key="other")
        self.reopen()
        with patch.object(self.runtime.acknowledgements, "blocked", return_value=True):
            with self.assertRaisesRegex(TaskStorageError, "TRANSPORT_RECONCILIATION_REQUIRED"):
                self.run_plan(resume=True)
        self.assertFalse(self.posts)
        self.assertEqual(self.attempts(), 1)
        self.reads["/simulations/one"] = {"status": "COMPLETE", "alpha": "Z"}
        self.alphas["/alphas/Z"] = dict(simulation_payload("REGULAR", self.settings, self.variant("z")),
                                        id="Z", tags=[])
        for _ in range(2):
            with self.assertRaisesRegex(TaskStorageError, "PLATFORM_ACK_REQUIRED"):
                self.run_plan(resume=True)
        self.assertEqual(self.current("other")["status"], "READ_BACK")
        self.assertEqual(self.current()["attempt_id"], original["attempt_id"])
        self.assertEqual(self.reader.inspect(self.grant.task_id)["pending_groups"], 1)
        self.assertIsNone(self.page()["rows"][0]["settled_at"])
        self.refuse(ready)
        self.assertEqual(len(self.posts), 1)

    def test_initial_delivery_refills_only_the_other_slot_after_unknown_post(self):
        self.scenario(slots=2)
        self.additional_groups = {"second": "z", "third": "rank(rank(z))"}
        self.seal_transport_plan(self.grant, self.batch, self.settings, "one", [self.variant()])
        attempts = []

        def respond(method, path, **kwargs):
            if method == "POST":
                expression = kwargs["json"]["regular"]
                attempts.append(expression)
                if expression == "rank(z)":
                    raise requests.ReadTimeout()
            response = self.network(method, path, **kwargs)
            if method == "POST":
                alpha = "A" + str(len(self.posts))
                self.reads[response.headers["Location"]] = {"status": "COMPLETE", "alpha": alpha}
                self.alphas["/alphas/" + alpha] = dict(kwargs["json"], id=alpha, tags=[])
            return response

        self.client.request = respond
        with self.assertRaisesRegex(TaskStorageError, "PLATFORM_ACK_REQUIRED"):
            self.run_plan(resume=False)
        self.assertCountEqual(attempts, ["rank(z)", *self.additional_groups.values()])
        self.assertEqual(self.current()["attempt_status"], "UNKNOWN")
        self.assertEqual(self.reader.inspect(self.grant.task_id)["pending_groups"], 1)
        self.assertEqual(self.attempts(), 3)
        self.assertEqual(self.results(), 2)
        self.assertIsNone(self.page()["rows"][0]["settled_at"])

    def test_saved_readback_diagnosis_does_not_precede_queued_submission(self):
        self.additional_groups = {"sibling": "z"}
        self.submit()
        self.complete()
        self.again()
        self.sibling()
        self.assertEqual(self.current()["status"],"READ_BACK")
        self.assertEqual(self.attempts(),2)

    def test_unknown_request_blocks_sibling_when_only_slot_is_occupied(self):
        self.additional_groups = {"waiting": "z"}
        self.blocked(slots=1)
        self.refuse(self.stage("z", key="waiting"))
        self.assertFalse(self.posts)
        self.assertEqual(self.attempts(), 1)

    def test_completed_sibling_does_not_clear_or_repost_unknown_request(self):
        self.additional_groups = {"sibling": "z"}
        unknown = self.blocked()
        self.sibling()
        self.assertEqual(self.current()["attempt_id"], unknown["attempt_id"])
        self.assertEqual(self.attempts(), 2)
        self.complete()
        self.assertEqual(self.again("sibling")["status"], "READ_BACK")
        self.assertEqual(self.current()["attempt_status"], "UNKNOWN")
        self.reopen()
        self.refuse(self.current())
        self.assertEqual(len(self.posts), 1)

    def test_fresh_dispatch_aggregation_does_not_retry_unknown_in_same_run(self):
        self.blocked()
        self.assertEqual(self.occupied(), 2)
        for _ in range(2):self.assertEqual(self.again()["attempt_status"],"UNKNOWN")
        self.assertEqual(self.attempts(),1)

    def test_all_unknown_slots_block_replenishment_before_another_model_packet(self):
        self.additional_groups = {"two": "rank(z)", "three": "rank(rank(z))"}
        self.scenario(slots=2)
        with patch.object(self.client, "request", side_effect=requests.ReadTimeout()):
            for key, expr in [("one", "z"), ("two", "rank(z)")]:
                self.assertEqual(self.groups.submit(self.grant, self.stage(expr, key=key))["attempt_status"], "UNKNOWN")
        with self.assertRaisesRegex(TaskStorageError, "PLATFORM_ACK_REQUIRED"):
            self.run_plan(resume=True)
        self.assertEqual(self.queue()["published_groups"], 2)
        # Full recovery has replaced the dispatch used to prepare the two original groups.
        position, = self.page()["rows"]
        self.batch = self.schedule.redispatch(self.grant, position, dispatch_id=uuid4().hex)
        self.refuse(self.stage("rank(rank(z))", key="three"))
        self.assertEqual(self.attempts(), 2)

    def test_consumer_confirms_remaining_capacity_before_producer_resumes(self):
        self.additional_groups = {"waiting": "z"}
        self.scenario(slots=1)
        self.groups.submit(self.grant,self.stage())
        waiting=self.stage("z",key="waiting")
        self.refuse(waiting)
        self.complete()
        self.again()
        self.assertEqual(self.groups.submit(self.grant,waiting)["attempt_status"],"SUBMITTED")

    def test_any_mismatched_child_blocks_the_entire_readback(self):
        self.children(second="COMPLETE")
        for child, field, value in (("A", "regular", "changed"), ("Z", "id", "wrong")):
            detail = self.alphas["/alphas/" + child]
            with self.subTest(child=child), patch.dict(detail, {field: value}):
                with self.assertRaises(PlatformError):
                    self.again()
                self.assertEqual(self.results(), 0)
