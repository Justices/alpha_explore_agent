"""Second review. Exercise direct commands with the same restricted PostgreSQL roles as production."""

from contextlib import nullcontext
from copy import deepcopy
import json
from unittest.mock import patch
from uuid import uuid4

from alpha_research.application.task_actions import required_roles
from alpha_research.application.task_composition import open_database_profiles, open_database_simulations
from alpha_research.application.cli import run_disposition
from alpha_research.cli_commands.parser import build_parser
from alpha_research.domain.field_diagnostics import target_key
from alpha_research.domain.requests import RegularRequest
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.postgresql.profiles import PlanningInputs
from tests.database_case import CONFIG, DatabaseCase, resolved
from tests.simulation_case import SimulationCase


class AdmissionContracts(DatabaseCase):
    def test_direct_continue_and_attribution_require_the_same_business_prerequisites(self):
        campaign = RegularRequest("finish original scope", "USA", universe="TOP", optimize_selected=True)
        running, _ = self.start(self.register(resolved(campaign)))
        closed = self.finish(running, "unresolved")
        for command in ("continue", "attribution"):
            with self.subTest(command=command), self.assertRaises(TaskStorageError):
                self.writer.requeue(closed, command=command, action_id=uuid4().hex)
            self.assertEqual(self.reader.inspect(closed["task_id"])["generation"], closed["generation"])
            self.assertEqual(self.occupied(), 0)
        self.assertEqual(self.reader.model_totals(closed["task_id"])["calls"], 0)
        self.assertEqual(self.writer.requeue(closed, command="resume", action_id=uuid4().hex)["generation"], 2)

    def diagnostic_request(self):
        self.setup_groups()
        self.seed()
        self.env["ALPHA_RESEARCH_DB_PROFILE_DSN"] = self.dsn + " user=task_profile"
        self.profiles = self.enterContext(open_database_profiles(environment=self.env))
        field = self.client.data["/data-fields"][0]
        scope = dict(region="USA", delay=1, universe="TOP")
        keys = ["a" * 64, "b" * 64]
        self.workspace = uuid4()
        settings, operators = self.admin.execute(
            "SELECT settings_at,operators_at FROM ar.platform_account WHERE account_id=%s", (self.account,)).fetchone()
        plans = [dict(key=key, condition=key, definition=fingerprint_json(field), supported=True,
                      plan=dict(field_id="z", ttl_days=7), settings_at=settings.isoformat(),
                      operators_at=operators.isoformat(), submission=key, history=key[:16]) for key in keys]
        return dict(scope, operation_id=uuid4().hex, allow_brain_simulation=True, simulation_budget_cap=2,
                    groups=[dict(dataset_id="demo", field_refs=[["z", fingerprint_json(field)]], missing_probes=keys)],
                    gap_sha256=fingerprint_json(plans), gap_observations=[], gap_conditions=plans,
                    gap_target=dict(scope, dataset_id="demo", field_id="z", requested=",".join(keys),
                                    target_sha256=target_key(self.namespace, scope, "demo", field)))

    def test_inverted_gap_order_and_stale_observations_cannot_create_a_second_plan(self):
        payload = self.diagnostic_request()
        stale = dict(payload, gap_observations=[dict(status="EXPIRED")])
        with self.assertRaisesRegex(TaskStorageError, "TASK_CHANGED"):
            self.profiles.prestudy(stale, CONFIG, self.workspace)
        first = self.profiles.prestudy(payload, CONFIG, self.workspace)
        self.assertEqual(first["status"], "ADMITTED")
        other = deepcopy(payload)
        other["operation_id"] = uuid4().hex
        other["gap_target"]["requested"] = ",".join(reversed(other["gap_target"]["requested"].split(",")))
        with self.assertRaisesRegex(TaskStorageError, "TASK_CHANGED"):
            self.profiles.prestudy(other, CONFIG, uuid4())
        self.assertEqual(self.sql("SELECT count(*) FROM ar.research_plan WHERE account_id=%s"), 1)

    def test_failed_target_reloads_reason_and_rechecks_conditions_on_continuation(self):
        request = self.diagnostic_request()
        with patch.object(PlanningInputs, "accept", side_effect=TaskStorageError("CAPACITY_WAIT")):
            plan = self.profiles.prestudy(request, CONFIG, self.workspace)
        row, = self.profiles.prestudy_receipt(plan["plan_id"])["tasks"]
        self.assertTrue(row["can_continue"])
        self.assertEqual(row["reason"], "CAPACITY_WAIT")
        from alpha_research.domain.catalog_storage import CatalogKey
        self.refresh(CatalogKey("operators"))
        retry = dict(operation_id=plan["plan_id"], plan_sha256=plan["plan_sha256"], mode="continue_admission",
                     target_operation_ids=[row["operation_id"]], allow_brain_simulation=True)
        self.profiles.prestudy(retry, CONFIG, self.workspace)
        current, = self.profiles.prestudy_receipt(plan["plan_id"])["tasks"]
        self.assertFalse(current["accepted"])
        self.assertFalse(current["can_continue"])
        self.assertEqual(current["reason"], "TASK_CHANGED")


class RecoveryContracts(SimulationCase):
    def test_narrow_capabilities_read_groups_without_submission_credentials(self):
        self.submit()
        self.complete(**{"is": {"sharpe": 1.2}})
        original = self.again()
        self.env.pop("ALPHA_RESEARCH_DB_RUNTIME_DSN")
        self.env["ALPHA_RESEARCH_DB_REVIEW_DSN"] = self.dsn + " user=task_review"
        for steps, role in ((["tag"], "TAGS"), (["review"], "REVIEW"), (["attribution", "settle"], "DISPATCH")):
            self.assertNotIn("RUNTIME", required_roles("batch", dict(steps=steps)))
            with open_database_simulations(runtime=self.runtime, environment=self.env, group_role=role,
                                           allow_tags=role == "TAGS") as groups:
                self.assertEqual(groups.read(self.grant.research_id, "one"), original)
        self.assertNotIn("RUNTIME", required_roles("attribution"))
        self.assertEqual(len(self.posts), 1)

    def test_cli_disposition_refuses_noncanonical_new_id_then_settles_original_only(self):
        from alpha_research.application.database import database_scope
        self.scenario()
        self.publish()
        closed = self.finish(self.task, "unresolved")
        target, = self.reader.recovery(closed)["targets"]
        payload = {key: target[key] for key in ("batch_id", "batch_revision", "research_id", "unit_id",
                                               "unit_revision", "group_sha", "member_digest")}
        payload.update(task_id=closed["task_id"], launch_id=closed["launch_id"], revision=closed["revision"],
                       confirm_abandon=True, reason="confirmed group", operation_id=str(uuid4()))
        parser = build_parser()
        with database_scope(self.env) as db, patch("alpha_research.application.cli.database_scope",
                                                   return_value=nullcontext(db)):
            def abandon():
                return run_disposition(parser.parse_args(["abandon-group", "--request", json.dumps(payload)]))
            with self.assertRaisesRegex(TaskStorageError, "PRECONDITION_REQUIRED"):
                abandon()
            payload["operation_id"] = uuid4().hex
            first = abandon()
            receipt = run_disposition(parser.parse_args(["settle-batch", "--task-id", closed["task_id"],
                                                          "--operation-id", payload["operation_id"]]))
            self.assertEqual(first["operation_id"], receipt["operation_id"])
            self.assertIsNone(receipt["pending_settlement"])
            self.assertTrue(abandon()["replayed"])
        self.assertEqual(len(self.posts), 0)
