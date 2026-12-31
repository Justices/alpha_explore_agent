"""Shared integration fixture. A new account, project, session and synthetic transport per case."""

from contextlib import ExitStack, closing
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import unittest
from uuid import uuid4

from alpha_research.agents.decisions import DecisionIdentity, DecisionRequest
from alpha_research.agents.model_contracts import ProviderResponse
from alpha_research.application.catalog_composition import open_catalog_maintenance
from alpha_research.application.database_tasks import register_research
from alpha_research.application.research_requests import ResolvedResearch
from alpha_research.application.task_composition import (
    open_database_batches,
    open_database_calls,
    open_database_supervisor,
    open_database_tasks,
    open_database_simulations,
)
from alpha_research.domain.catalog_storage import CatalogKey
from alpha_research.domain.requests import RegularRequest, SuperRequest, OptimizationRequest
from alpha_research.domain.task_execution import ExecutionGrant, TaskStorageError
from tests.postgresql_instance import fixture_runtime, fixture_target
from tests.postgresql_instance import regression_cluster
from tests.test_postgresql_catalog import SyntheticClient


POLICY = {"max_calls": 10, "max_reported_tokens": 1000, "failover": "manual"}
CONFIG = {
    "model": {
        "provider": "role_router",
        "default_role": "research_lead",
        "roles": {"research_lead": {"backend": "offline"}},
        "backends": {"offline": {"provider": "mock"}},
    }
}


def resolved(request):
    return ResolvedResearch.for_workspace(request, uuid4())


def feedback_request(result_id, draft):
    observation = draft["observation"]
    return dict(result_id=str(result_id), task_id=observation["task_id"], batch_ref=observation["batch_id"],
                sha256=draft["proposal_sha256"])


def options():
    return dict(
        operation_id=uuid4().hex,
        workspace_id=uuid4(),
        slots=2,
        task_name="测试",
        configuration={"config": {"scope": {"region": "USA"}}},
        governance=POLICY,
    )


def occupancy_snapshot(account, summary, deadlines):
    return dict(summary=summary, account_id=str(account), contract="brain_occupancy_check_v2",
                coverage=dict(complete=True, disjoint=True, manifest_id=uuid4().hex,
                              requests=[dict(request_id=uuid4().hex, active_until=end) for end in deadlines]),
                active_until=deadlines)


class DatabaseCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dsn, cls.admin = regression_cluster()

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.client = SyntheticClient()
        self.runtime = self.enterContext(closing(fixture_runtime(self.client)))
        self.namespace = self.runtime.account_namespace()
        self.project, self.account = uuid4(), uuid4()
        self.admin.execute(
            "INSERT INTO ar.project(project_id,project_key) VALUES(%s,%s)", (self.project, self.project.hex)
        )
        self.admin.execute(
            """INSERT INTO ar.platform_account(account_id,origin,account_namespace,source_type,
                              runtime_id,reconciled) VALUES(%s,%s,%s,'LIVE','test-runtime',true)""",
            (self.account, self.client.base_url, self.namespace),
        )
        self.env = {
            "ALPHA_RESEARCH_DB_PROJECT": self.project.hex,
            "ALPHA_RESEARCH_DB_TARGET": fixture_target(self.admin),
            "ALPHA_RESEARCH_DB_ACCOUNT_NAMESPACE": self.namespace,
            "ALPHA_RESEARCH_DB_ORIGIN": self.client.base_url,
            "ALPHA_RESEARCH_DB_SOURCE": "LIVE",
            "ALPHA_RESEARCH_DB_CATALOG_DSN": self.dsn + " user=catalog_writer",
            "ALPHA_RESEARCH_DB_TASK_READ_DSN": self.dsn + " user=task_reader",
            "ALPHA_RESEARCH_DB_CONTROL_DSN": self.dsn + " user=task_control",
            "ALPHA_RESEARCH_DB_OBSERVER_DSN": self.dsn + " user=task_observer",
            "ALPHA_RESEARCH_DB_DISPOSITION_DSN": self.dsn + " user=task_disposition",
            "ALPHA_RESEARCH_DB_SUPERVISOR_DSN": self.dsn + " user=task_supervisor",
            "ALPHA_RESEARCH_DB_DISPATCH_DSN": self.dsn + " user=task_dispatcher",
            "ALPHA_RESEARCH_DB_MODEL_DSN": self.dsn + " user=task_model",
            "ALPHA_RESEARCH_DB_TAGS_DSN": self.dsn + " user=task_tags",
            "ALPHA_RESEARCH_DB_RUNTIME_DSN": self.dsn + " user=task_runtime",
        }
        self.writer = self.enterContext(open_database_supervisor(environment=self.env))
        self.reader = self.enterContext(open_database_tasks(environment=self.env))
        self.schedule = self.enterContext(open_database_batches(environment=self.env))
        self.catalog = self.enterContext(open_catalog_maintenance(environment=self.env))
        self.lease = uuid4()
        self.request = resolved(RegularRequest("check thesis", "USA", universe="TOP", max_batches=1))

    def register(self, req=None, **kw):
        return register_research(self.writer, req or self.request, **{**options(), **kw})

    def external_occupancy(self, slots):
        """A later observation may exhaust capacity while the current task holds its allocation."""
        stamp = "2025-12-01T11:22:33.000000Z"
        body = occupancy_snapshot(self.account, {"checked_at": stamp}, ["2099-01-01T00:00:00Z"] * slots)
        self.record_occupancy(stamp, body)

    def record_occupancy(self, stamp, body, account=None):
        from tests.postgresql_instance import fixture_records

        with self.admin.transaction():
            db = fixture_records(self.admin, account or self.account, self.project)
            db.proof("platform_account", db.account_id, stamp, "brain_occupancy_check", body,
                     protocol="brain_occupancy_check_v2", metadata=body)

    def proof_body(self, kind, **keys):
        from tests.postgresql_instance import fixture_records

        db = fixture_records(self.admin, self.account, self.project)
        ref = db.require("research_evidence", project_id=db.project_id, kind=kind, **keys)
        return db.doc(ref["evidence_id"])

    def action(self, task_id):
        row = self.reader.inspect(task_id)
        return dict(launch_id=row["launch_id"], revision=row["revision"], action_id=uuid4().hex)

    def recovery_target(self, task_id, batch_id, *, steps=None):
        options = self.reader.recovery(self.reader.inspect(task_id))["recovery_actions"]
        matches = [item["target"] for item in options if item["target"]["batch_id"] == batch_id
                   and (item["target"]["steps"] == steps if steps else "reconcile" in item["target"]["steps"])]
        self.assertEqual(len(matches), 1, options)
        return matches[0]

    def claim(self, task):
        if not hasattr(self, "owner_epoch"):
            self.ownership = self.enterContext(ExitStack())
            self.owner_epoch = self.ownership.enter_context(self.writer.runtime("test-runtime"))
        return self.writer.claim(task, runtime_id="test-runtime", runtime_epoch=self.owner_epoch, lease=self.lease)

    def start(self, queued=None):
        prepared = self.writer.prepare(self.claim(queued or self.register()), self.lease, process_id=101)
        running = self.writer.activate(prepared, self.lease)
        return running, ExecutionGrant.from_session(running, self.lease)

    def receipt(self, task, **kw):
        return {
            "task_id": task["task_id"],
            "launch_id": task["launch_id"],
            "process_id": 101,
            "runtime_id": "test-runtime",
            "runtime_epoch": getattr(self, "owner_epoch", 1),
            "kind": "launch_exit",
            "exit_code": 0,
            "reason": "supervisor witnessed exit",
            **kw,
        }

    def finish(self, task, status):
        draining = self.writer.drain(task, self.lease)
        ended = self.writer.finish(
            draining, self.lease, status=status, reason="verified", unresolved_refs=[]
        )
        self.assertEqual(ended["launch_status"], "running")
        receipt = self.writer.close(ended, self.lease, receipt=self.receipt(ended))
        if hasattr(self, "owner_epoch") and not self.sql(
            "SELECT count(*) FROM ar.task_execution WHERE account_id=%s AND closed_at IS NULL AND reserved_slots IS NOT NULL"
        ):
            self.ownership.close()
            del self.owner_epoch
        return receipt

    def sql(self, query, *args):
        return self.admin.execute(query, (self.account, *args)).fetchone()[0]

    def occupied(self):
        return self.reader.capacity()["occupied"]

    def refresh(self, key):
        return self.catalog.refresh(key, self.runtime.catalog_maintenance)["version"]

    def seed(self, datasets=("demo",), universes=("TOP",)):
        self.client.universes = list(universes)
        self.refresh(CatalogKey("settings"))
        for universe in universes:
            self.client.data["/data-sets"] = [
                {
                    "id": name,
                    "name": name,
                    "region": "USA",
                    "delay": 1,
                    "universe": universe,
                    "category": {"id": "analyst"},
                }
                for name in datasets
            ]
            self.refresh(CatalogKey("datasets", "USA", 1, universe))
        if "demo" in datasets:
            return self.refresh(CatalogKey("fields", "USA", 1, "TOP", "demo"))

    def dispatch(self, grant, batch, version, **override):
        args = dict(
            dispatch_id="dispatch1",
            case_key="case",
            platform_run_id="run",
            field_version=version,
            fields=("a", "z"),
        )
        return self.schedule.dispatch(grant, batch, **{**args, **override})

    def model_session(self, *, config=None, policy=None):
        config = config or CONFIG
        fields = self.field_version = self.seed()
        task, grant = self.start(self.register(configuration=config, governance=policy or POLICY))
        self.schedule.freeze_scope(grant)
        position = self.schedule.reserve(grant, batch_id="model-batch")
        batch = self.dispatch(grant, position, fields)
        model = self.enterContext(open_database_calls(configuration=config, environment=self.env))
        identity = DecisionIdentity.for_research(task["business_research_id"], dataset_id="demo")
        request = DecisionRequest.create(
            "construct_batch", {"dataset_id": "demo", "core_fields": ["a"]}, identity=identity
        )
        return model, request, task, grant, batch

    def setup_groups(self):
        self.runtime.runtime_id = "test-runtime"
        self.client.data["/data-fields"][0]["description"] = "Synthetic field"
        self.client.data["/operators"] = [{"name": "rank", "scope": ["REGULAR"], "definition": "rank(x)"}]
        self.refresh(CatalogKey("operators"))
        self.groups = self.enterContext(
            open_database_simulations(runtime=self.runtime, environment=self.env,
                                      approve_submission=self.writer.approve_submission,
                                      revoked=self.writer.delivery_revoked)
        )
        self.settings = dict(
            instrument_type="EQUITY",
            region="USA",
            universe="TOP",
            delay=1,
            decay=1,
            neutralization="MARKET",
            truncation=0.08,
            pasteurization="ON",
            unit_handling="VERIFY",
            nan_handling="OFF",
            language="FASTEXPR",
            visualization=False,
            max_trade="OFF",
        )
        self.posts, self.reads, self.alphas = [], {}, {}

    def network(self, method, path, **kwargs):
        if method == "POST":
            self.assertEqual(path, "/simulations")
            self.posts.append(kwargs["json"])
            return SimpleNamespace(
                status_code=201,
                headers={
                    "Location": "/simulations/one"
                    if len(self.posts) == 1
                    else f"/simulations/group{len(self.posts)}"
                },
            )
        if method == "PATCH":
            self.assertEqual(set(kwargs["json"]), {"tags"})
            self.alphas[path].update(kwargs["json"])
            return SimpleNamespace(status_code=204)
        self.assertEqual(method, "GET")
        body = self.alphas[path] if path.startswith("/alphas/") else self.reads[path]
        return SimpleNamespace(status_code=200, json=lambda: body)

    def variant(self, expression="rank(z)"):
        return {
            "expression": expression,
            "name": expression,
            "research": dict.fromkeys(
                (
                    "idea",
                    "data_rationale",
                    "operator_rationale",
                    "field_relationship",
                    "settings_rationale",
                    "expected_behavior",
                    "failure_criterion",
                ),
                "synthetic",
            ),
        }

    def seal_transport_plan(self, grant, batch, settings, key, variants):
        """Provide the frozen upstream input for tests that exercise only the transport."""
        if not 1 <= len(variants) <= 8 or self.schedule.generation(grant, batch):
            return
        groups = [{"key": key, "variants": variants}]
        groups.extend({"key": name, "variants": [self.variant(expression)]}
                      for name, expression in getattr(self, "additional_groups", {}).items())
        self.schedule.generation(grant, batch, {"groups": groups, "settings": settings})

    def charged(self, *, count=1):
        self.setup_groups()
        self.model, self.decision, self.task, grant, batch = self.model_session()
        self.client.request = self.network
        self.batch = batch
        variants = [self.variant(), self.variant("z")][:count]
        self.seal_transport_plan(grant, batch, self.settings, "one", variants)
        packet = self.groups.publish(
            grant, batch, group_key="one", settings=self.settings, variants=variants
        )
        self.assertEqual(packet["status"], "PUBLISHED")
        prepared = self.groups.prepare(grant, batch, packet)
        self.assertEqual(prepared["status"], "PREPARED")
        charged = self.groups.charge(grant, batch, prepared)
        self.assertEqual(self.groups.charge(grant, batch, prepared), charged)
        return grant, charged

    def task_progress(self, task):
        (row,) = self.reader.report("tasks", task_id=task["task_id"])["rows"]
        return row["attrs"]

    def readback_fixture(self):
        grant, charged = self.charged()
        submitted = self.groups.submit(grant, charged)
        self.assertEqual(submitted["attempt_status"], "SUBMITTED")
        with self.assertRaises(TaskStorageError):
            self.groups.submit(grant, charged)
        self.assertEqual(len(self.posts), 1)
        self.reads["/simulations/one"] = {"status": "COMPLETE", "alpha": "AA"}
        self.alphas["/alphas/AA"] = {**self.posts[0], "id": "AA", "tags": ["existing"], "is": {"sharpe": 0}}
        packet = self.groups.reconcile(grant.research_id, "one")
        self.assertEqual(packet["status"], "READ_BACK")
        self.assertEqual(packet["readback"]["members"][0]["metrics"], {"sharpe": 0})
        verified = self.groups.verify_tags(grant, "one")
        self.assertIsNotNone(verified["results"][0]["tag_receipt_id"])
        self.assertEqual(self.alphas["/alphas/AA"]["tags"], ["existing", "DS:demo", "ORG_ALPHA"])
        self.assertEqual(self.groups.reconcile(grant.research_id, "one"), verified)

    def production_fixture(self, *, datasets=("demo",)):
        from alpha_research.config import default_config
        from alpha_research.integrations.brain.runtime.database_account import DatabaseAccount

        self.setup_groups()
        self.client.neutral.append("NONE")
        self.client.data["/operators"].extend(
            [
                {"name": "if_else", "scope": ["REGULAR"], "definition": "if_else(condition, x, y)"},
                {"name": "is_nan", "scope": ["REGULAR"], "definition": "is_nan(x)"},
            ]
        )
        self.refresh(CatalogKey("operators"))
        self.client.data["/data-fields"][0].update(coverage=0.9, dateCoverage=0.95)
        schema = self.client._schema()
        schema.update(
            selectionHandling={"choices": [{"value": "POSITIVE"}]},
            componentActivation={"choices": [{"value": "IS"}]},
            selectionLimit={"minValue": 1, "type": "integer"},
        )
        schema["truncation"] = {"type": "float", "minValue": 0, "maxValue": 1}
        for key, value in (
            ("unitHandling", "VERIFY"),
            ("nanHandling", "OFF"),
            ("pasteurization", "ON"),
            ("maxTrade", "OFF"),
        ):
            schema[key] = {"choices": [{"value": value}]}
        self.client._schema = lambda: schema
        self.seed(datasets)
        self.env.update(
            ALPHA_RESEARCH_DB_READ_DSN=self.dsn + " user=catalog_reader",
            ALPHA_RESEARCH_DB_REVIEW_DSN=self.dsn + " user=task_review",
            ALPHA_RESEARCH_DB_PROFILE_DSN=self.dsn + " user=task_profile",
        )
        config = {**default_config(), **CONFIG}
        config["scope"].update({k: v for k, v in self.settings.items() if k in config["scope"]})
        self.client.request = self.network
        self.reads["/simulations/one"] = {"status": "COMPLETE", "alpha": "AA"}
        from alpha_research.simulation.settings import to_platform_settings

        self.alphas["/alphas/AA"] = {
            "id": "AA",
            "type": "REGULAR",
            "regular": "rank(z)",
            "settings": to_platform_settings(self.settings),
            "tags": [],
            "is": {"checks": []},
        }
        runtime = DatabaseAccount(client=self.client, environment=self.env)
        runtime.account_namespace = lambda: self.namespace
        return runtime, config

    @staticmethod
    def provider(invocation):
        if invocation.task == "construct_batch":
            proposal = dict.fromkeys(
                (
                    "hypothesis",
                    "expected_sign",
                    "data_rationale",
                    "operator_rationale",
                    "field_relationship",
                    "settings_rationale",
                    "failure_criterion",
                ),
                "synthetic",
            )
            proposal["variants"] = [{"expression": "rank(z)", "reason": "test"}]
        elif invocation.task == "review_signal_expressions":
            row = invocation.context["variants"][0]
            components = [
                dict(item, assessment="informative", contribution="test") for item in row["components"]
            ]
            proposal = {
                "reviews": [
                    {
                        "expression": row["expression"],
                        "components": components,
                        "reason": "test",
                        "hypothesis_consistent": True,
                        "material_risk_unresolved": False,
                        "risks": [],
                        "verdict": "PASS",
                    }
                ]
            }
        elif invocation.task == "attribute_results":
            proposal = {"summary": "synthetic"}
        else:
            raise AssertionError(invocation.task)
        return ProviderResponse.create(proposal)

    @staticmethod
    def native_review_response(invocation):
        reviews = [
            dict(part, components=[dict(item, assessment="informative", contribution="test")
                                   for item in part["components"]], verdict="PASS", reason="synthetic",
                 risks=[], hypothesis_consistent=True, material_risk_unresolved=False)
            for part in invocation.context["parts"]
        ]
        return ProviderResponse.create(dict(reviews=reviews, overall_verdict="PASS",
            overall_hypothesis_consistent=True, overall_reason="synthetic",
            overall_material_risk_unresolved=False, overall_risks=[]))

    @staticmethod
    def optimization_experiment():
        return dict(changes=["Change the ranking to measure turnover sensitivity."],
                    experiment=dict(target_category="performance", evidence_refs=["source_alpha"],
                                    expected_effect="Lower turnover", acceptable_tradeoffs=["Lower coverage"],
                                    falsification="Turnover does not decrease."))

    def drive_native(self, super_alpha, *, interrupt_review=False):
        from alpha_research.application.task_composition import database_application
        from alpha_research.simulation.settings import to_platform_settings

        runtime, config = self.production_fixture()
        source = {
            "id": "SRC",
            "type": "REGULAR",
            "regular": {"code": "z"},
            "settings": to_platform_settings(self.settings),
        }
        self.alphas["/alphas/SRC"] = source
        settings = dict(
            self.settings, selectionHandling="POSITIVE", componentActivation="IS", selectionLimit=3
        )
        runtime.submitted = lambda: [dict(source, status="ACTIVE")]
        if super_alpha:
            self.alphas["/alphas/AA"] = dict(
                id="AA",
                tags=[],
                type="SUPER", settings=to_platform_settings(settings), selection="turnover", combo="1",
            )

        def complete(invocation):
            if invocation.task == "review_native_signal":
                return self.native_review_response(invocation)
            proposal = dict(hypothesis="test", rationale="synthetic", failure_criterion="test")
            if super_alpha:
                proposal.update(selection="turnover", combo="1", settings=settings)
            else:
                proposal.update(expression="rank(z)", research=self.variant()["research"],
                                **self.optimization_experiment())
            return ProviderResponse.create(proposal)

        with database_application(
            environment=self.env,
            runtime=runtime,
            model_factory=lambda model: SimpleNamespace(complete=complete),
        ) as app:
            queued = (
                self.register(resolved(SuperRequest("super", "USA", max_iterations=3)), configuration=config)
                if super_alpha
                else self.register(
                    resolved(OptimizationRequest("opt", "SRC", max_iterations=3)), configuration=config, source_details=source
                )
            )
            tid = queued["task_id"]
            if interrupt_review:
                from unittest.mock import patch
                from alpha_research.application.qualification_review import RecordedReviews
                with patch.object(RecordedReviews, "assess", side_effect=RuntimeError("interrupted before review")):
                    app.supervisor.dispatch()
                    self.assertEqual(app.supervisor.wait(tid, external_timeout=60)["status"], "unresolved")
                self.assertEqual(len(self.posts), 1)
                bid = self.reader.batches(tid)["rows"][0]["batch_id"]
                app.supervisor.resume(tid, command="batch", target=self.recovery_target(tid, bid), **self.action(tid))
            else:
                app.supervisor.dispatch()
            receipt = app.supervisor.wait(tid, external_timeout=60)
            self.assertEqual(receipt["status"], "completed", receipt)
            self.assertEqual(len(self.posts), 1)
            self.assertTrue(self.reader.report("reviews")["rows"])
            batch, = self.reader.batches(tid)["rows"]
            decision = batch["iteration_decision"]
            self.assertEqual(decision["action"], "stop")
            self.assertIn(decision["reason"], {"EVALUATION_PENDING", "EVIDENCE_PENDING"})
            projected, = self.reader.report("batches", task_id=tid)["rows"]
            self.assertEqual(projected["attrs"]["iteration_decision"], decision)

    def native_super_group(self):
        self.setup_groups()
        schema = self.client._schema()
        schema.update(
            selectionHandling={"choices": [{"value": "POSITIVE"}]},
            componentActivation={"choices": [{"value": "IS"}]},
            selectionLimit={"minValue": 1, "type": "integer"},
        )
        self.client._schema = lambda: schema
        self.seed()
        task, grant = self.start(self.register(resolved(SuperRequest("combo", "USA", max_iterations=1))))
        batch = self.schedule.start_native(
            grant, batch_id="s", run_id="super", inputs={"objective": "combo"}, dispatch_id="d"
        )
        batch = self.schedule.native_action(grant, batch, action="bind", platform_batch_id="wire")
        self.client.request = self.network
        settings = dict(
            self.settings, selectionHandling="POSITIVE", componentActivation="IS", selectionLimit=3
        )
        variant = {
            "name": "signal",
            "selection": "turnover",
            "combo": "1",
            "research": {"reason": "synthetic"},
        }
        packet = self.groups.publish(grant, batch, group_key="one", settings=settings, variants=[variant])
        return task, grant, batch, packet
