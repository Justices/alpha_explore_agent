"""Make unrelated historical facts coexist in one disposable PostgreSQL backup."""

from contextlib import closing
from datetime import datetime, timezone
from uuid import uuid4

from alpha_research.application.catalog_composition import open_catalog_queries
from alpha_research.application.task_composition import (
    open_database_batches, open_database_reviews, open_database_simulations, open_database_supervisor,
)
from alpha_research.config import default_config
from alpha_research.domain.task_execution import current_revision
from alpha_research.state.fingerprint import canonical_json_bytes, fingerprint_json
from workbench.application.database import DatabaseWorkbench


def legacy_generation(address, admin):
    """Use the original pre-registry SQL, a synthetic catalog and isolated service logins."""
    from contextlib import ExitStack
    from alpha_research.application.catalog_composition import open_catalog_maintenance
    from alpha_research.domain.catalog_storage import CatalogBinding, CatalogKey
    from alpha_research.domain.requests import RegularRequest
    from alpha_research.state.postgresql.roles import LOGINS
    from alpha_research.state.postgresql.simulations import SimulationStore
    from alpha_research.state.postgresql.sql import Statement, session
    from alpha_research.state.postgresql.transactions import Transactions
    from tests.database_case import DatabaseCase, resolved
    from tests.postgresql_instance import fixture_runtime
    from tests.test_postgresql_catalog import SyntheticClient

    cluster, name = admin.execute("SELECT current_setting('cluster_name'),current_database()").fetchone()
    if not cluster.startswith("fixture_") or not name.startswith("isolated_"):
        raise AssertionError("Legacy producer requires an isolated test database")

    class LegacyLogin:
        def __init__(self, login):
            self.login = login

        def verify(self, queries):
            queries.run(session.RESEARCH_PATH)
            pin = Statement("""SELECT current_setting('cluster_name')=%s AND current_database()=%s
                AND current_user=session_user AND current_user=%s AND to_regnamespace('ar_deploy') IS NULL
                AND to_regnamespace('ar_rehearsal') IS NULL AS ok""")
            if not queries.one(pin, (cluster, name, self.login))["ok"]:
                raise AssertionError("Legacy fixture connection changed")

    class LegacyServices:
        def __init__(self, binding):
            self.binding = binding
            self.services = {}

        def available(self, role):
            return role in ("SUPERVISOR", "DISPATCH", "CATALOG", "RUNTIME")

        def role(self, role):
            if not self.available(role):
                raise AssertionError("Unexpected role")
            if role not in self.services:
                login = LOGINS[role]
                db = Transactions(address + " user=" + login, self.binding, target=LegacyLogin(login))
                self.services[role] = stack.enter_context(closing(db))
            return self.services[role]

    with ExitStack() as stack:
        case = DatabaseCase()
        stack.callback(case.doCleanups)
        case.admin, case.project, case.account, case.lease = admin, uuid4(), uuid4(), uuid4()
        case.client = SyntheticClient()
        case.runtime = stack.enter_context(closing(fixture_runtime(case.client)))
        binding = CatalogBinding(case.project.hex, case.client.base_url, case.runtime.account_namespace(), "LIVE")
        admin.execute("INSERT INTO ar.project(project_id,project_key) VALUES(%s,%s)", (case.project, case.project.hex))
        admin.execute("""INSERT INTO ar.platform_account(account_id,origin,account_namespace,source_type,
            runtime_id,reconciled) VALUES(%s,%s,%s,'LIVE','test-runtime',true)""",
            (case.account, case.client.base_url, binding.account_namespace))
        db = LegacyServices(binding)
        case.writer = stack.enter_context(open_database_supervisor(databases=db))
        case.catalog = stack.enter_context(open_catalog_maintenance(databases=db))
        case.schedule = stack.enter_context(open_database_batches(databases=db))
        case.client.data["/operators"] = [{"name": "rank", "scope": ["REGULAR"], "definition": "rank(x)"}]
        case.refresh(CatalogKey("operators"))
        version = case.seed()
        case.request = resolved(RegularRequest("legacy generation", "USA", universe="TOP", max_batches=1))
        task, grant = case.start()
        case.schedule.freeze_scope(grant)
        batch = case.dispatch(grant, case.schedule.reserve(grant, batch_id="old-batch"), version)
        original = SimulationStore(db.role("RUNTIME")).context(grant, batch)
        packet = {k: original[k] for k in ("pool_id", "settings_id", "operators_id")}
        packet.update(policy="field_packets_10_v1", budget=None, evidence={})
        saved = case.schedule.generation_progress(grant, batch, offset=-1, checkpoint=packet)
        case.assertEqual(saved, packet)
        case.finish(task, "unresolved")
        return canonical_json_bytes(saved)


def queued_history(admin, a, p, version, command):
    """Write synthetic historical rows through original keys. All triggers stay enabled."""
    tid, rid, launch, operation = (uuid4().hex for _ in range(4))
    ws = uuid4()
    req = dict(workflow="super", objective="legacy", region="USA", max_iterations=1)
    config = {"model": "offline"}
    digest = fingerprint_json(req)
    revision = fingerprint_json({"task": tid})

    def proof(owner, ref, key, kind, body, parent=None, source=None):
        return admin.execute("SELECT ar.task_proof(%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                                  (a, p, owner, ref, key, kind, canonical_json_bytes(body),
                                   parent, source)).fetchone()[0]

    with admin.transaction():
        request = proof("task", tid, "request", "task_request", req)
        cfg = proof("task", tid, "configuration", "task_configuration", config, request, digest)
        policy = proof("research", rid, "policy", "research_policy", {}, cfg, fingerprint_json(config))
        admin.execute("""
            INSERT INTO ar.research_task(account_id,project_id,task_id,workspace_id,layout,operation_id,
                request_sha,configuration_sha,request_id,configuration_id,task_name,kind,workflow,mode,
                status,contract_version,slots,revision,created_at,updated_at)
            VALUES(%s,%s,%s,%s,'isolated',%s,%s,%s,%s,%s,'legacy','research','super','super',
                'queued',%s,8,%s,now(),now())
        """, (a, p, tid, ws, operation, digest, fingerprint_json(config), request, cfg, version, revision))
        admin.execute("""
            INSERT INTO ar.research_run(account_id,project_id,task_id,workspace_id,research_id,
                business_research_id,mode,workflow,objective,request_id,policy_id,contract_version,
                status,revision,created_at,updated_at,request_region,max_iterations)
            VALUES(%s,%s,%s,%s,%s,%s,'super','super','legacy',%s,%s,%s,'queued',1,now(),now(),'USA',1)
        """, (a, p, tid, ws, rid, "super:" + tid, request, policy, version))
        manifest = dict(launch_id=launch, task_id=tid, operation_id=operation, generation=1,
                        command=command, target=None, research_id=rid, contract_version=version,
                        request_id=str(request), configuration_id=str(cfg), policy_id=str(policy),
                        prior_revision=revision, prior_stop_reason=None)
        receipt = proof("launch", launch, "manifest", "launch_manifest", manifest, request, digest)
        admin.execute("""
            INSERT INTO ar.task_execution(account_id,task_id,launch_id,generation,status,manifest_id,created_at)
            VALUES(%s,%s,%s,1,'queued',%s,now())
        """, (a, tid, launch, receipt))
    return launch


def tombstone(case):
    task = case.register()
    removal = current_revision(task)
    removal.pop("session_revision")
    env = dict(case.env, ALPHA_RESEARCH_DB_CLEANUP_DSN=case.dsn + " user=task_cleanup")
    with closing(DatabaseWorkbench(env)) as app:
        case.assertTrue(app.remove(dict(removal, confirm=True))["deleted"])


def reviewed_signal(case, lifetime):
    case.observed(finish=True)
    configuration = dict(default_config(), review_freshness_seconds=lifetime)
    case.review = case.enterContext(open_database_reviews(configuration=configuration, environment=case.env))
    checked = datetime.now(timezone.utc)
    result = case.assess(evidence_refs={"checked_at": checked.isoformat(), "local_self_correlation": case.local()})
    case.assertEqual(case.review.current()[0]["candidate_status"], "CANDIDATE")
    return result["review_id"]


def shared_observation(case):
    """One closed diagnostic, one other project reusing it, no second POST."""
    case.setup_groups()
    fields = case.seed()
    pools = []

    def batch_for(key):
        task, grant = case.start()
        case.schedule.freeze_scope(grant)
        position = case.schedule.reserve(grant, batch_id=key)
        batch = case.dispatch(grant, position, fields, dispatch_id="dispatch-" + key,
                              case_key="case-" + key, platform_run_id="run-" + key)
        pool = case.sql("SELECT pool_id FROM ar.research_batch WHERE account_id=%s AND batch_id=%s", key)
        pools.append((case.project, pool))
        return task, grant, batch

    case.task, case.grant, case.batch = batch_for("original")
    case.client.request = case.network
    packet = case.publish("rank(z)", diagnostic=True)
    prepared = case.groups.prepare(case.grant, case.batch, packet)
    case.groups.submit(case.grant, case.groups.charge(case.grant, case.batch, prepared))
    case.complete(**{"is": {"longCount": 0, "shortCount": 0}})
    case.again()
    case.groups.verify_tags(case.grant, "one")
    first = case.sql("SELECT observation_id FROM ar.probe_observation WHERE account_id=%s")
    case.assertEqual(case.groups.close_probe(first)["status"], "PARTIAL")
    case.finish(case.task, "unresolved")

    case.project = uuid4()
    case.admin.execute("INSERT INTO ar.project(project_id,project_key) VALUES(%s,%s)",
                       (case.project, case.project.hex))
    env = dict(case.env, ALPHA_RESEARCH_DB_PROJECT=case.project.hex,
               ALPHA_RESEARCH_DB_READ_DSN=case.dsn + " user=catalog_reader")
    with open_catalog_queries(environment=env) as catalog:
        fields, _ = catalog.status(fields.key)
    case.writer = case.enterContext(open_database_supervisor(environment=env))
    case.schedule = case.enterContext(open_database_batches(environment=env))
    other = case.enterContext(open_database_simulations(runtime=case.runtime, environment=env,
                                                       approve_submission=case.writer.approve_submission,
                                                       revoked=case.writer.delivery_revoked))
    task, grant, batch = batch_for("peer")
    probe = dict(dimension="nominal_coverage", parameter="raw", adapter="matrix", expression="rank(z)")
    reused = other.claim_probe(grant, batch, field_id="z", probe=probe, settings=case.settings)
    case.assertEqual((reused["status"], str(reused["reused_id"])), ("REUSED", str(first)))
    case.assertEqual(len(case.posts), 1)
    case.finish(task, "unresolved")
    return pools


def start_child_optimization(case):
    """Complete the original Regular dispatch and its two decisions, then open the child."""
    from alpha_research.agents.decisions import DecisionRequest
    from alpha_research.agents.model_contracts import ProviderResponse
    from alpha_research.domain.requests import RegularRequest
    from alpha_research.domain.task_execution import TaskStorageError
    from tests.database_case import resolved

    case.request = resolved(RegularRequest("check thesis", "USA", universe="TOP", max_batches=1, optimize_selected=True))
    grant, charged = case.charged()
    case.groups.submit(grant, charged)
    case.reads["/simulations/one"] = {"status": "COMPLETE", "alpha": "AA"}
    case.alphas["/alphas/AA"] = {**case.posts[0], "id": "AA", "tags": []}
    case.alphas["/alphas/AA"]["is"] = {"sharpe": 1.2, "fitness": 0.7}
    packet = case.groups.reconcile(grant.research_id, "one")
    report = {"generation_complete": True, "generation_outcome": "admitted_families"}
    with case.assertRaises(TaskStorageError):
        case.schedule.complete(grant, case.batch, cursor=1, report=report)
    case.groups.verify_tags(grant, "one")
    closed = case.schedule.complete(grant, case.batch, cursor=1, report=report)
    with case.assertRaises(TaskStorageError):
        case.schedule.complete_scope(grant, closed)
    part = packet["parts"][0]
    decision = DecisionRequest.create(
        "attribute_results", {"part": part["manifest"]}, identity=case.decision.identity
    )
    ticket = case.model.reserve(grant, closed, decision, position=part["position_key"])
    case.model.settle(ticket, response=ProviderResponse.create({"summary": "recorded"}))
    case.assertTrue(case.model.adopt_attribution(ticket)["adopted"])
    scope = case.schedule.complete_scope(grant, closed)
    case.assertEqual(scope["manifest"]["dataset_id"], "demo")
    choice = dict(result_id=packet["results"][0]["result_id"], business_id="child-A", iterations=1)
    with case.assertRaises(TaskStorageError):
        case.schedule.open_child(grant, closed, **choice)
    selection = DecisionRequest.create("review_dataset_results", scope["context"], identity=case.decision.identity)
    ticket = case.model.reserve(grant, dict(closed, batch_id=None), selection, position=scope["position"])
    case.model.settle(ticket, response=ProviderResponse.create(dict(summary="measured", selection="AA",
        selection_reason="Fitness 0.7, test the turnover cost using a slower decay on this source.")))
    decision = case.schedule.dataset_selection(grant, closed)["decision"]
    case.assertEqual((decision["selection"]["result_id"], decision["branch"]), (choice["result_id"], "authorized"))
    child = case.schedule.open_child(grant, closed, **choice)
    case.assertEqual(child, case.schedule.open_child(grant, closed, **choice))
    with case.assertRaises(TaskStorageError):
        case.schedule.open_child(grant, closed, **{**choice, "iterations": 2})
    position = case.schedule.start_native(
        child,
        batch_id="child-batch",
        run_id="child",
        inputs={"round": 1},
        dispatch_id="dispatch-2",
        platform_batch_id="child-platform",
        source=case.alphas["/alphas/AA"],
        field_version=case.field_version,
        fields=["z"],
    )
    return child, position
