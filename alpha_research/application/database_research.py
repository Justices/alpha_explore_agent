"""Drive the database-backed workflows within the current launch capability."""

from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
import time
from uuid import uuid4

from alpha_research.agents.decisions import DecisionIdentity, DecisionRequest
from alpha_research.agents.model_contracts import ProviderRequest
from alpha_research.application.database_proposals import (
    BatchDecisions, native_proposal, regular_proposal, regular_settings,
)
from alpha_research.domain.catalog_storage import CatalogKey
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.qualification.contracts import QualificationEvidence
from alpha_research.simulation.settings import to_platform_settings
from alpha_research.workflows.regular.field_probe_plan import candidates, _fill_selection


def _id():
    return uuid4().hex


class ResearchWorker:
    def __init__(self, catalog, reader, configuration, profiles, execution, model_factory):
        self.catalog, self.reader, self.configuration = catalog, reader, configuration
        self.profiles, self.execution, self.model_factory = profiles, execution, model_factory

    def run(self, grant, inputs):
        config = inputs["configuration"]
        if inputs["workflow"] == "optimization":
            config = config["configuration"]
        model = None

        def check_stop():
            current = self.reader.inspect(grant.task_id)
            if (current["launch_id"] != grant.launch_id or current.get("stop_requested_at")
                    or self.reader.capacity()["stop_requested"]):
                raise TaskStorageError("TASK_STOPPED")
            return False

        def invoke(request, call_id):
            nonlocal model
            check_stop()
            if model is None:
                model = self.model_factory(config["model"])
            return model.complete(ProviderRequest.create(request.task, request.context, call_id=call_id))

        if inputs["mode"] == "profile":
            with self.profiles() as service:
                return service.run(grant, inputs["request"]["plan_sha256"], self.configuration.snapshot(None),
                                   invoke=invoke, check_stop=check_stop)
        with self.execution(config) as services:
            run = ResearchRun(grant, inputs, config, self.catalog, *services, invoke, check_stop)
            if inputs["command"] != "start":
                offset = 0
                while True:
                    rows = self.reader.batches(grant.task_id, offset=offset, limit=100)["rows"]
                    for batch in rows:
                        run.recover(batch)
                    if len(rows) < 100:
                        break
                    offset += len(rows)
                if inputs["command"] not in ("resume", "continue"):
                    return
            run.start()


class ResearchRun:
    def __init__(self, grant, inputs, config, catalog, schedule, groups, worker, reviews, invoke, check_stop):
        self.grant, self.inputs, self.config, self.catalog = grant, inputs, config, catalog
        self.schedule, self.groups, self.worker, self.reviews = schedule, groups, worker, reviews
        self.invoke, self.check_stop = invoke, check_stop
        self.request = inputs["request"] or {}
        self.business = inputs["business_research_id"]

    def start(self):
        self.check_stop()
        mode = self.inputs["mode"]
        self.catalog.document(CatalogKey("settings"), prepare=True)
        self.catalog.document(CatalogKey("operators"), prepare=True)
        if mode == "field_prestudy":
            return self.prestudy()
        if mode in ("super", "optimization"):
            return self.native()
        if self.inputs["command"] == "start":
            self.catalog.regular(self.request)
        scope = self.schedule.freeze_scope(self.grant)
        if not scope["items"]:
            return
        while True:
            self.check_stop()
            cursor = self.schedule.cursor(self.grant)
            if not cursor["more"]:
                return
            limit = self.inputs["expression_limit"]
            remaining = None if limit is None else limit - cursor["charged"]
            if remaining is not None and remaining <= 0:
                raise TaskStorageError("EXPRESSION_LIMIT_REACHED")
            batch = self.schedule.reserve(self.grant, batch_id=_id())
            self.regular(batch, scope, remaining)

    def regular(self, position, scope, remaining):
        grant = self.grant
        item = position if position["combination_id"] else scope["items"][(position["attempt_no"] - 1) % len(scope["items"])]
        version, fields = self.catalog.pool(item)
        case_key = position["combination_id"] or position["batch_id"]
        batch = self.schedule.dispatch(grant, position, dispatch_id=_id(), field_version=version, fields=fields,
                                       case_key=case_key, platform_run_id=case_key)
        facts = self.groups.context(grant, batch)
        decisions = BatchDecisions(self.worker, grant, batch, self.business, self.invoke)
        settings = regular_settings(self.config, self.request["objective"], decisions, batch, facts)
        evidence = self.schedule.consume_fields(grant, batch)
        selected = []
        for index in range(0, len(facts["fields"]), 10):
            self.check_stop()
            if remaining is not None and len(selected) >= remaining:
                break
            selected.extend(regular_proposal(
                decisions, self.request, facts, settings, fields=facts["fields"][index:index + 10], evidence=evidence,
                remaining=None if remaining is None else remaining - len(selected)))
        groups = [{"key": _id(), "variants": selected[i:i + 8]} for i in range(0, len(selected), 8)]
        plan = self.schedule.generation(grant, batch, {"settings": settings, "groups": groups})
        self.execute_plan(batch, plan)

    def execute_plan(self, batch, plan):
        if not plan:
            raise TaskStorageError("INCOMPLETE_GENERATION")
        existing = set(batch["groups"])
        if existing - {g["key"] for g in plan["groups"]}:
            raise TaskStorageError("UNEXPECTED_GROUP")

        def process(group):
            key = group["key"]
            if key in existing:
                return self.collect(key)
            return self.simulate(batch, plan["settings"], group["variants"], group_key=key)

        with ThreadPoolExecutor(max_workers=self.inputs["slots"]) as pool:
            packets = list(pool.map(process, plan["groups"]))
        peers = [row["alpha_id"] for packet in packets for row in packet["results"]]
        for packet in packets:
            self.assess(packet, peers)
        self.close_regular(batch, len(peers))

    def attribute(self, batch):
        identity = DecisionIdentity.for_research(self.business, dataset_id=batch["dataset_id"])
        for part in self.schedule.attributions(self.grant, batch):
            request = DecisionRequest.create("attribute_results", {"part": part["manifest"]}, identity=identity)
            current = {**batch, "launch_id": self.grant.launch_id, "execution_id": self.grant.execution_id}
            self.worker.decide(self.grant, current, request, position=part["position_key"], invoke=self.invoke)

    def close_regular(self, batch, count):
        report = {"generation_complete": True,
                  "generation_outcome": "admitted_families" if count else "no_selected_hypothesis"}
        closed = self.schedule.complete(self.grant, batch, cursor=count, report=report)
        self.attribute(closed)
        if closed["dataset_ready"] or (not closed["combination_id"] and not self.schedule.cursor(self.grant)["more"]):
            self.worker.finish_scope(self.grant, closed)

    def simulate(self, batch, settings, variants, **options):
        self.check_stop()
        key = options.pop("group_key", None) or _id()
        self.worker.submit_new(self.grant, batch, group_key=key, settings=settings, variants=variants, **options)
        return self.collect(key)

    def collect(self, key):
        deadline = time.monotonic() + self.config["exec"]["multisim_wait_threshold_s"]
        while True:
            packet = self.worker.reconcile(self.grant.research_id, key)
            if packet["status"] == "READ_BACK":
                return packet
            if packet["attempt_status"] != "SUBMITTED" or time.monotonic() >= deadline:
                raise TaskStorageError("SIMULATION_RECONCILIATION_REQUIRED")
            self.check_stop()
            time.sleep(2)

    def assess(self, packet, contenders=()):
        results = []
        for i, row in enumerate(packet["results"], 1):
            peers = [identity for identity in contenders if identity != row["alpha_id"]]
            facts = self.catalog.account.qualification(packet, i - 1, self.config["gate"]["self_corr_max"], peers)
            evidence = QualificationEvidence.collect(
                workflow=packet["kind"], alpha_id=row["alpha_id"], candidate_ref=row["result_id"],
                source_ref=packet["readback_id"], details=packet["readback"]["details"][i - 1], **facts)
            results.append(self.reviews.assess(packet, i, evidence, review_id=uuid4()))
        return results

    def source(self):
        return self.catalog.source(self.request["source_alpha_id"], self.inputs["region"])

    def native(self):
        grant = self.grant
        while self.schedule.cursor(grant)["more"]:
            self.check_stop()
            source = self.source() if self.inputs["workflow"] == "optimization" else None
            version, fields, evidence = None, (), {}
            if source and source["type"] == "REGULAR":
                version, fields = self.catalog.source_fields(source)
            else:
                delay = source["settings"]["delay"] if source else self.request.get("delay")
                evidence = self.catalog.super_scope(self.inputs["region"], delay)
            inputs = {"request": self.request, "evidence": evidence}
            if source:
                settings = source["settings"]
                inputs["scope"] = dict(instrument_type=settings.get("instrumentType", "EQUITY"),
                                       region=settings["region"], delay=settings["delay"], universe=settings["universe"])
            batch = self.schedule.start_native(grant, batch_id=_id(), run_id=_id(), dispatch_id=_id(),
                                               platform_batch_id=_id(), source=source, field_version=version,
                                               fields=fields, inputs=inputs)
            if source:
                evidence = dict(evidence, advisory_feedback=self.schedule.consume_advisories(grant, batch))
            facts = self.groups.context(grant, batch)
            decisions = BatchDecisions(self.worker, grant, batch, self.business, self.invoke)
            proposal, settings, variant = native_proposal(decisions, self.request, facts, source, evidence)
            branch = None
            if source:
                branch = _id()
                parts = ({"regular": variant["expression"]} if source["type"] == "REGULAR"
                         else {k: variant[k] for k in ("selection", "combo")})
                payload = {"type": source["type"], "settings": to_platform_settings(settings), **parts}
                self.schedule.native_action(grant, batch, action="before", branch_id=branch, source=self.source(),
                                            proposal={**proposal, "payload": payload})
            packet = self.simulate(batch, settings, [variant], branch_id=branch)
            if source:
                self.schedule.native_action(grant, batch, action="after", branch_id=branch, source=self.source())
            assessment = self.assess(packet)[0]
            self.schedule.complete(grant, batch, cursor=0, report={"review": assessment["review_id"]})
            if (assessment["preferred_status"] == "PREFERRED" or "PENDING" in assessment["candidate_status"]
                    or "PENDING" in assessment["preferred_status"]):
                return

    def prestudy(self):
        grant = self.grant
        batch = self.schedule.prestudy(grant, batch_id=_id(), dispatch_id=_id(), platform_run_id=_id())
        facts = self.groups.context(grant, batch)
        settings = regular_settings(self.config, "Field diagnostic preparation", SimpleNamespace(identity=None),
                                    batch, facts, diagnostic=True)
        target = next(g for g in self.inputs["plan"]["request"]["groups"] if g["dataset_id"] == facts["dataset_id"])
        context = SimpleNamespace(scope=settings, fields=facts["fields"], dataset_id=facts["dataset_id"],
                                  memory_account_namespace=self.catalog.account.account_namespace(),
                                  operators={row["name"] for row in facts["operators"]}, operator_catalog=facts["operators"],
                                  field_diagnostics_contract="field_diagnostics_v3", field_prestudy=target,
                                  field_diagnostic_policy={"max_probes": self.inputs["expression_limit"]})
        entries = candidates(context)
        allowed = _fill_selection(context, entries)
        count = 0
        for probe, supported in entries:
            if not supported or (allowed is not None and probe["probe_key"] not in allowed):
                continue
            if count >= self.inputs["expression_limit"]:
                break
            self.check_stop()
            claim = self.groups.claim_probe(grant, batch, field_id=probe["field_id"], probe=probe, settings=settings)
            if claim["status"] == "IN_FLIGHT":
                identity = claim["observation_id"]
                variant = dict(probe, name=probe["probe_key"], observation_id=identity)
                self.simulate(batch, settings, [variant], diagnostic=True)
                self.groups.close_probe(identity)
                count += 1
        if not entries or not any(supported for _, supported in entries):
            raise TaskStorageError("NO_SUPPORTED_DIAGNOSTICS")
        self.schedule.complete(grant, batch, cursor=0, report={"observations": count})

    def recover(self, batch):
        command, target = self.inputs["command"], self.inputs["target"]
        if command in ("batch", "prestudy") and batch["batch_id"] != target:
            return
        if command == "attribution" and batch["status"] != "completed":
            return
        if batch["status"] == "completed":
            if batch["attribution"] in ("pending", "unresolved"):
                self.attribute(batch)
            return
        if command not in ("resume", "continue"):
            for key in batch["groups"]:
                original = self.groups.read(self.grant.research_id, key)
                if command == "intent" and target != str(original["intent_id"]):
                    continue
                self.collect(key)
            return
        if batch["status"] == "reserved":
            cursor = self.schedule.cursor(self.grant)
            limit = self.inputs["expression_limit"]
            self.regular(batch, self.schedule.freeze_scope(self.grant),
                         None if limit is None else max(0, limit - cursor["charged"]))
            return
        if self.inputs["mode"] == "campaign":
            current = self.schedule.redispatch(self.grant, batch, dispatch_id=_id())
            self.execute_plan(current, self.schedule.generation(self.grant, current))
