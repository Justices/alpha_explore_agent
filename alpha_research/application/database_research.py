"""Drive the database-backed workflows within the current launch capability."""

from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from types import SimpleNamespace
import time
from uuid import UUID, uuid4, uuid5

from alpha_research.agents.decisions import DecisionIdentity, DecisionRequest
from alpha_research.agents.model_contracts import ProviderRequest
from alpha_research.application.database_proposals import (
    BatchDecisions, native_proposal, regular_proposal, regular_settings,
)
from alpha_research.application.research_requests import scope_constraint
from alpha_research.domain.catalog_storage import CatalogKey
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.qualification.contracts import QualificationEvidence
from alpha_research.simulation.settings import to_platform_settings
from alpha_research.state.fingerprint import fingerprint_json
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
        if mode in ("field_prestudy", "super", "optimization"):
            self.prepare_catalogs()
            return self.prestudy() if mode == "field_prestudy" else self.native()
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

    def prepare_catalogs(self):
        for kind in ("settings", "operators"):
            self.catalog.document(CatalogKey(kind), prepare=True)

    def regular(self, position, scope, remaining):
        grant = self.grant
        self.prepare_catalogs()
        item = position if position["combination_id"] else scope["items"][(position["attempt_no"] - 1) % len(scope["items"])]
        case_key = position["combination_id"] or position["batch_id"]
        if self.inputs["mode"] == "case":
            case_key = fingerprint_json([grant.research_id, *(item[k] for k in ("region", "delay", "universe", "dataset_id", "category"))])
        batch = self.schedule.dispatch_selected(grant, position, dispatch_id=_id(), select_fields=lambda: self.catalog.pool(item),
                                                case_key=case_key, platform_run_id=case_key)
        self.execute_plan(batch, remaining)

    def sealed_groups(self, batch, remaining):
        grant = self.grant
        plan = self.schedule.generation(grant, batch)
        if plan:
            for group in plan["groups"]:
                yield plan["settings"], group
            return
        progress = self.schedule.generation_progress(grant, batch)
        facts = self.groups.context(grant, batch)
        seed = progress["input"]
        if seed is None:
            seed = self.schedule.generation_progress(grant, batch, offset=-1, checkpoint={
                "policy": "field_packets_10_v1", "pool_id": facts["pool_id"], "budget": remaining,
                "settings_id": facts["settings_id"], "operators_id": facts["operators_id"],
                "evidence": self.schedule.consume_fields(grant, batch)})
        if any(seed[k] != facts[k] for k in ("pool_id", "settings_id", "operators_id")):
            raise TaskStorageError("GENERATION_INPUTS_CHANGED")
        remaining = seed["budget"]
        segments = {s["offset"]: s for s in progress["segments"]}
        groups = []
        choices = BatchDecisions(self.worker, grant, batch, self.business, self.invoke, position="settings")
        settings = (segments[0]["settings"] if segments else
                    regular_settings(self.config, self.request["objective"], choices, batch, facts))
        for offset in range(0, len(facts["fields"]), 10):
            self.check_stop()
            part = segments.get(offset)
            if part is None:
                fields = facts["fields"][offset:offset + 10]
                decisions = BatchDecisions(self.worker, grant, batch, self.business, self.invoke, position=f"fields:{offset}")
                families, rejected = regular_proposal(decisions, self.request, facts, settings, fields=fields,
                                                      evidence=seed["evidence"], remaining=remaining)
                part = self.schedule.generation_progress(grant, batch, offset=offset, checkpoint={
                    "offset": offset, "next": offset + len(fields), "fields": [f["id"] for f in fields],
                    "settings": settings, "calls": decisions.calls, "unselected": rejected,
                    "groups": [{"key": _id(), "variants": rows} for rows in families]})
            for group in part["groups"]:
                groups.append(group)
                if remaining is not None:
                    remaining -= len(group["variants"])
                yield settings, group
        self.schedule.generation(grant, batch, {"settings": settings, "groups": groups})

    def execute_plan(self, batch, remaining):
        existing = set(batch["groups"])

        def process(settings, group):
            key = group["key"]
            if key in existing:
                packet = self.groups.read(self.grant.research_id, key)
                self.worker.resume_unsent(self.grant, batch, packet)
                return self.collect(key)
            return self.simulate(batch, settings, group["variants"], group_key=key)

        pending, order, results = set(), [], {}
        with ThreadPoolExecutor(max_workers=self.inputs["slots"]) as pool:
            for settings, group in self.sealed_groups(batch, remaining):
                if len(pending) >= self.inputs["slots"]:
                    done, pending = wait(pending, return_when=FIRST_COMPLETED)
                    for job in done:
                        packet = job.result()
                        results[packet["group_key"]] = packet
                order.append(group["key"])
                pending.add(pool.submit(process, settings, group))
            for job in pending:
                packet = job.result()
                results[packet["group_key"]] = packet
        if existing.difference(order):
            raise TaskStorageError("UNEXPECTED_GROUP")
        packets = [results[key] for key in order]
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
        self.finish_regular(closed)

    def finish_regular(self, closed):
        if closed["attribution"] in ("pending", "partial", "unresolved"):
            self.attribute(closed)
        if closed["dataset_ready"]:
            review = self.schedule.complete_scope(self.grant, closed)
            self.review_dataset(closed, review)
        elif closed["regular_scope_ready"] and not closed["case_closed"]:
            self.schedule.complete_scope(self.grant, closed)

    def review_dataset(self, closed, state):
        full = self.inputs["command"] in ("start", "resume", "continue")
        if "context" in state:
            if not full:
                return
            context = state["context"]
            identity = DecisionIdentity.for_research(self.business, dataset_id=context["dataset_id"])
            request = DecisionRequest.create("review_dataset_results", context, identity=identity)
            scope = dict(research_id=self.grant.research_id, execution_id=self.grant.execution_id, launch_id=self.grant.launch_id)
            self.worker.decide(self.grant, scope, request, position=state["position"], invoke=self.invoke)
            state = self.schedule.dataset_selection(self.grant, closed)
        decision = state["decision"]
        if not full or decision["branch"] != "authorized" or state["child_status"] == "completed":
            return
        source = decision["selection"]
        business = "optimization:" + decision["subtask_id"]
        grant = self.schedule.open_child(self.grant, dict(closed, batch_id=source["batch_id"]),
                                         result_id=source["result_id"], business_id=business, iterations=1)
        request = dict(objective=self.request["objective"], source_alpha_id=source["alpha_id"],
                       dataset_id=decision["dataset_id"], selection_reason=decision["selection_reason"])
        inputs = dict(self.inputs, mode="optimization", workflow="optimization", request=request, business_research_id=business)
        child = ResearchRun(grant, inputs, self.config, self.catalog, self.schedule, self.groups,
                            self.worker, self.reviews, self.invoke, self.check_stop)
        batches = state["child_batches"]
        if batches:
            batch = batches[0]
            if batch["status"] != "completed":
                current = self.schedule.native_action(grant, batch, action="resume", dispatch_id=_id())
                if current["groups"]:
                    key, = current["groups"]
                    original = self.groups.read(grant.research_id, key)
                    self.worker.resume_unsent(grant, current, original)
                    child.finish_native(current, child.collect(key))
                    return
                child.native_iteration(current)
            else:
                self.schedule.complete_scope(grant, batch)
        else:
            child.native()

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
            if packet["attempt_status"] in ("SUBMITTING", "UNKNOWN") and not packet["location"]:
                reason = "ORIGINAL_SENDER_PROOF_REQUIRED" if not packet["marker_id"] else "PLATFORM_ACK_REQUIRED"
                raise TaskStorageError(reason)
            if packet["attempt_status"] != "SUBMITTED" or time.monotonic() >= deadline:
                raise TaskStorageError("SIMULATION_RECONCILIATION_REQUIRED")
            self.check_stop()
            time.sleep(2)

    def assess(self, packet, contenders=()):
        results = []
        for i, row in enumerate(packet["results"], 1):
            if row["review"]:
                results.append(row["review"])
                continue
            peers = set(contenders)
            if packet["kind"] == "regular":
                if packet["case_peers"] is None:
                    raise TaskStorageError("CASE_PEER_EVIDENCE_REQUIRED")
                peers.update(packet["case_peers"])
            peers = sorted(peers - {row["alpha_id"]})
            facts = self.catalog.account.qualification(packet, i - 1, self.config["gate"]["self_corr_max"], peers)
            evidence = QualificationEvidence.collect(
                workflow=packet["kind"], alpha_id=row["alpha_id"], candidate_ref=row["result_id"],
                source_ref=packet["readback_id"], details=packet["readback"]["details"][i - 1], **facts)
            results.append(self.reviews.assess(packet, i, evidence, review_id=uuid5(UUID(row["result_id"]), "initial-review")))
        return results

    def source(self):
        return self.catalog.source(self.request["source_alpha_id"], self.inputs["region"])

    def native(self):
        grant = self.grant
        while self.schedule.cursor(grant)["more"]:
            self.check_stop()
            assessment = self.native_iteration()
            if self.request.get("selection_reason"):
                return
            if (assessment["preferred_status"] == "PREFERRED" or "PENDING" in assessment["candidate_status"]
                    or "PENDING" in assessment["preferred_status"]):
                return

    def native_iteration(self, batch=None):
        grant = self.grant
        source = self.source() if self.inputs["workflow"] == "optimization" else None
        evidence, fields, version = {}, (), None
        if source and source["type"] == "REGULAR":
            if batch is None:
                dataset = scope_constraint(self.request.get("dataset_id"),
                                           (self.config.get("scope") or {}).get("dataset_id"), "Dataset")
                version, fields = self.catalog.source_fields(source, dataset_id=dataset)
        else:
            delay = source["settings"]["delay"] if source else self.request.get("delay")
            evidence = self.catalog.super_scope(self.inputs["region"], delay)
        if batch is None:
            inputs = {"request": self.request, "evidence": evidence}
            if source:
                settings = source["settings"]
                inputs["scope"] = dict(instrument_type=settings.get("instrumentType", "EQUITY"),
                                       region=settings["region"], delay=settings["delay"], universe=settings["universe"])
            batch = self.schedule.start_native(grant, batch_id=_id(), run_id=_id(), dispatch_id=_id(),
                                               platform_batch_id=_id(), source=source, field_version=version,
                                               fields=fields, inputs=inputs)
        evidence = dict(evidence, advisory_feedback=self.schedule.consume_advisories(grant, batch))
        facts = self.groups.context(grant, batch)
        decisions = BatchDecisions(self.worker, grant, batch, self.business, self.invoke)
        proposal, settings, variant = native_proposal(decisions, self.request, facts, source, evidence)
        branch = None
        if source:
            branch = uuid5(UUID(batch["batch_id"]), "optimization-branch").hex
            parts = ({"regular": variant["expression"]} if source["type"] == "REGULAR"
                     else {k: variant[k] for k in ("selection", "combo")})
            payload = {"type": source["type"], "settings": to_platform_settings(settings), **parts}
            self.schedule.native_action(grant, batch, action="before", branch_id=branch, source=self.source(),
                                        proposal={**proposal, "payload": payload})
        return self.finish_native(batch, self.simulate(batch, settings, [variant], branch_id=branch))

    def finish_native(self, batch, packet):
        if packet["kind"] == "optimization" and not packet["source_checked"]:
            self.schedule.native_action(self.grant, batch, action="after", branch_id=packet["group"]["branch_id"],
                                        source=self.source())
        assessment = self.assess(packet)[0]
        closed = self.schedule.complete(self.grant, batch, cursor=0, report={"review": assessment["review_id"]})
        if self.request.get("selection_reason"):
            self.schedule.complete_scope(self.grant, closed)
        return assessment

    def prestudy(self, batch=None):
        grant = self.grant
        recovering = batch is not None
        if not recovering:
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
        count, missing, observations = 0, False, []
        for probe, supported in entries:
            if not supported or (allowed is not None and probe["probe_key"] not in allowed):
                continue
            if count >= self.inputs["expression_limit"]:
                break
            self.check_stop()
            claim = self.groups.claim_probe(grant, batch, field_id=probe["field_id"], probe=probe, settings=settings)
            if claim["status"] in ("CLAIM_PENDING", "MISSING_ORIGINAL_CLAIM", "FAILED"):
                missing = True
                continue
            if claim["status"] == "IN_FLIGHT":
                identity = claim["observation_id"]
                if recovering:
                    if not claim["group_key"]:
                        missing = True
                        continue
                    try:
                        packet = self.collect(claim["group_key"])
                    except TaskStorageError as error:
                        if error.code not in {"PLATFORM_ACK_REQUIRED", "ORIGINAL_SENDER_PROOF_REQUIRED",
                                              "SIMULATION_RECONCILIATION_REQUIRED"}:
                            raise
                        count += 1
                        missing = True
                        continue
                    member = packet["group"]["members"][claim["member_no"] - 1]["variant"]
                    if packet["kind"] != "diagnostic" or member["observation_id"] != identity or member["name"] != probe["probe_key"]:
                        raise TaskStorageError("DIAGNOSTIC_RECEIPT_MISMATCH")
                else:
                    variant = dict(probe, name=probe["probe_key"], observation_id=identity)
                    self.simulate(batch, settings, [variant], diagnostic=True)
                claim = self.groups.close_probe(identity)
            observations.append({"observation_id": claim["observation_id"], "status": claim["status"],
                                 "field_id": probe["field_id"], "probe_key": probe["probe_key"],
                                 "reused_id": claim.get("reused_id")})
            if claim.get("unit_id"):
                count += 1
        if missing:
            raise TaskStorageError("DIAGNOSTIC_PLAN_INCOMPLETE")
        if not entries or not any(supported for _, supported in entries):
            raise TaskStorageError("NO_SUPPORTED_DIAGNOSTICS")
        self.schedule.complete(grant, batch, cursor=0, report={"observations": count, "probe_results": observations})

    def recover(self, batch):
        command, target = self.inputs["command"], self.inputs["target"]
        if command in ("batch", "prestudy") and batch["batch_id"] != target:
            return
        if command == "attribution" and batch["status"] != "completed":
            return
        if batch["status"] == "completed":
            if command == "attribution":
                if batch["attribution"] in ("pending", "partial", "unresolved"):
                    self.attribute(batch)
            elif command in ("batch", "resume", "continue") and self.inputs["mode"] in ("campaign", "case", "batch"):
                self.finish_regular(batch)
            return
        if command in ("batch", "prestudy"):
            if self.inputs["mode"] in ("super", "optimization"):
                if len(batch["groups"]) != 1:
                    raise TaskStorageError("NATIVE_READBACK_REQUIRED")
                current = self.schedule.native_action(self.grant, batch, action="resume", dispatch_id=_id())
                return self.finish_native(current, self.collect(batch["groups"][0]))
            current = self.schedule.redispatch(self.grant, batch, dispatch_id=_id())
            if command == "prestudy":
                return self.prestudy(current)
            plan = self.schedule.generation(self.grant, current)
            if not plan or set(current["groups"]) != {g["key"] for g in plan["groups"]}:
                raise TaskStorageError("INCOMPLETE_GENERATION")
            packets = [self.collect(g["key"]) for g in plan["groups"]]
            peers = [row["alpha_id"] for packet in packets for row in packet["results"]]
            for packet in packets:
                self.assess(packet, peers)
            return self.close_regular(current, len(peers))
        if command not in ("resume", "continue"):
            for key in batch["groups"]:
                original = self.groups.read(self.grant.research_id, key)
                if command == "intent" and target != str(original["intent_id"]):
                    continue
                if command == "intent" and original["attempt_status"] == "PROVEN_UNSENT":
                    self.check_stop()
                    self.groups.submit(self.grant, original, retry_attempt=original["attempt_id"])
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
            for key in current["groups"]:
                packet = self.groups.read(self.grant.research_id, key)
                if packet["attempt_id"] is not None:
                    self.collect(key)
            limit = self.inputs["expression_limit"]
            remaining = None if limit is None else max(0, limit - self.schedule.cursor(self.grant)["charged"])
            self.execute_plan(current, remaining)
