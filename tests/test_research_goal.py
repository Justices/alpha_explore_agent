"""Contract tests for goal admission, proof freshness and settlement after drain."""

import json
from dataclasses import replace
from unittest import TestCase

from alpha_research.application.research_requests import regular_campaign_id
from alpha_research.cli_commands.parser import build_parser
from alpha_research.domain.research_goal import evaluate_goal, validate_goal
from alpha_research.domain.requests import RegularRequest, SuperRequest, request_record
from alpha_research.domain.task_execution import ResearchExit
from workbench.api.requests import launch_request


class ResearchGoalTests(TestCase):
    goal = dict(qualification="CANDIDATE", count=2, margin_gt_bp=10)
    now = "2026-01-01T00:00:00Z"

    def row(self, alpha, margin="0.0010000000000000000001", **values):
        ref = dict(alpha_id=alpha, result_id="r", research_id="case", readback_id="b", review_id="v",
                   evidence_sha="sha", valid_until="2026-01-02T00:00:00Z")
        return dict(dict(alpha_id=alpha, candidate_status="CANDIDATE", preferred_status="NOT_PREFERRED",
                         margin=margin, ref=ref), **values)

    def test_latest_review_only_and_strict_unrounded_margin(self):
        rows = [self.row("a"), self.row("a"), self.row("b", "0.001"), self.row("c", child=True)]
        facts = dict(as_of=self.now, rows=rows)
        result = evaluate_goal(self.goal, facts)
        self.assertEqual((result["status"], result["matched_count"]), ("not_met", 1))
        self.assertEqual(evaluate_goal(dict(self.goal, include_optimizations=True), facts)["status"], "met")
        rows.insert(0, self.row("a", candidate_status="EVIDENCE_PENDING"))
        result = evaluate_goal(self.goal, facts)
        self.assertEqual((result["status"], result["matched_count"]), ("pending", 0))
        self.assertFalse(result["evidence_refs"])

    def test_freshness_missing_read_and_preferred_do_not_promote_candidates(self):
        row = self.row("a", preferred_status="PREFERRED")
        goal = dict(self.goal, qualification="PREFERRED", count=1)
        facts = dict(as_of=self.now, rows=[row, self.row("b", None, preferred_status="PREFERRED")])
        self.assertEqual(evaluate_goal(goal, facts)["status"], "met")
        row["ref"]["valid_until"] = self.now
        self.assertEqual(evaluate_goal(goal, facts)["status"], "pending")
        row.update(candidate_status="METRICS_FAILED")
        row["ref"]["valid_until"] = "2027-01-01T00:00:00Z"
        self.assertEqual(evaluate_goal(goal, facts)["matched_count"], 0)
        self.assertIsNone(evaluate_goal(goal, None)["matched_count"])
        self.assertEqual(evaluate_goal(None, None)["status"], "not_configured")

    def test_cli_http_and_campaign_identity(self):
        regular = RegularRequest("two alphas", "USA")
        self.assertNotIn("goal_criteria", request_record(regular))
        configured = replace(regular, goal_criteria=self.goal)
        self.assertNotEqual(regular_campaign_id(regular), regular_campaign_id(configured))
        for command, workflow, scope in [("run-campaign", "regular", {"region": "USA"}),
                                         ("run-super", "super", {"region": "USA"}),
                                         ("run-optimization", "optimization", {"alpha_id": "SRC"})]:
            data = dict(scope, workflow=workflow, objective="text", goal_criteria=self.goal)
            _, args = launch_request(data, planning=False)
            cli = build_parser().parse_args([command, "--objective=text", "--goal-criteria=" + json.dumps(self.goal),
                *["--" + k.replace("_", "-") + "=" + v for k, v in scope.items()]])
            self.assertEqual(cli.goal_criteria, args.goal_criteria)
            with self.assertRaises(ValueError):
                launch_request(dict(data, goal_criteria=None), planning=False)
            with self.assertRaises(ValueError):
                launch_request(data, planning=True)

    def test_invalid_values_and_child_scope_fail_closed(self):
        for values in (dict(count=True), dict(count=1.5), dict(count=0), dict(qualification="ACTIVE"),
                       dict(margin_gt_bp=float("inf")), dict(margin_gt_bp=True), dict(other="x"),
                       dict(include_optimizations=True), dict(include_optimizations=1)):
            with self.subTest(values=values), self.assertRaises(ValueError):
                validate_goal(dict(self.goal, **values))
        goal = dict(self.goal, include_optimizations=True)
        self.assertEqual(RegularRequest("text", "USA", optimize_selected=True, goal_criteria=goal).goal_criteria, goal)
        with self.assertRaises(ValueError):
            SuperRequest("text", "USA", goal_criteria=goal)
        with self.assertRaises(ValueError):
            RegularRequest("text", "USA", mode="field_prestudy", goal_criteria=self.goal)

    def test_user_stop_and_incurred_work_take_precedence_over_early_exit(self):
        stop = dict(stop_id="proof", reason_code="GOAL_REACHED")
        result = ResearchExit.from_stop(stop)
        state = dict(research_stop=stop, unsettled=True)
        self.assertEqual(result.settlement(state), ("partial", "GOAL_REACHED", []))
        self.assertEqual(result.settlement(dict(state, unsettled=False))[0], "completed")
        state["obligation_refs"] = ["batch:one"]
        self.assertEqual(result.settlement(state), ("unresolved", "outstanding evidence", ["batch:one"]))
        self.assertEqual(result.settlement(dict(state, stop_requested_at=self.now))[0], "stopped")
        self.assertEqual(result.settlement(dict(state, research_stop=None))[0], "unresolved")
