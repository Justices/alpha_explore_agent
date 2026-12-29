"""Drive the database-backed workflows within the current launch capability."""

from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from time import monotonic, sleep
from uuid import UUID, uuid4, uuid5

from alpha_research.agents.decisions import DecisionIdentity, DecisionRequest
from alpha_research.agents.model_contracts import ProviderRequest
from alpha_research.application.database_proposals import (
    BatchDecisions, native_proposal,
)
from alpha_research.application.research_requests import scope_constraint
from alpha_research.domain.catalog_storage import CatalogKey
from alpha_research.domain.optimization import source_properties_digest
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.application.database_model import ModelDelivery
from alpha_research.simulation.members import verified_readback
from alpha_research.simulation.settings import to_platform_settings
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.application.probe_execution import execute_probes
from alpha_research.application.regular_generation import sealed_groups
from alpha_research.application.recover_batch import (
    check_position, recover_batch, recover_intent, recover_member, recover_remaining_results, recovery_scope,
)


def _id():
    return uuid4().hex


class ResearchWorker:
    def __init__(self, catalog, reader, configuration, profiles, execution, model_factory, *, qualify,
                 account_namespace, delivery):
        self._delivery = delivery
        self.qualify, self.account_namespace = qualify, account_namespace
        self.catalog, self.reader, self.configuration = catalog, reader, configuration
        self.profiles, self.execution, self.model_factory = profiles, execution, model_factory

    def run(self, grant, inputs):
        command = inputs["command"]
        if command == "reconcile" or (inputs["mode"] == "profile" and command not in ("start", "resume")):
            raise TaskStorageError("OBSERVATION_ONLY")
        config = inputs["configuration"]
        if inputs["workflow"] == "optimization":
            config = config["configuration"]
        delivery = self._delivery(grant)
        model = None

        def check_stop():
            current = self.reader.inspect(grant.task_id)
            capacity = self.reader.capacity()
            if (delivery.revoked()
                    or current["launch_id"] != grant.launch_id or current.get("stop_requested_at")
                    or capacity["stop_requested"] or not capacity["reconciled"] or not capacity["capacity_valid"]):
                raise TaskStorageError("TASK_STOPPED")
            return False

        def complete(prepared, _):
            nonlocal model
            if model is None:
                model = self.model_factory(config["model"])
                check_stop()
            return model.complete(prepared)

        def prepare(request, call_id):
            return ProviderRequest.create(request.task, request.context, call_id=call_id)

        invoke = ModelDelivery(check_stop, complete, prepare=prepare, handoff=delivery.handoff)
        if inputs["mode"] == "profile":
            with self.profiles() as service:
                return service.run(grant, inputs["request"]["plan_sha256"], self.configuration.snapshot(None),
                                   invoke=invoke, check_stop=check_stop)
        with self.execution(config, inputs, delivery) as build_run:
            run = build_run(grant, inputs, config, self.catalog, invoke=invoke, check_stop=check_stop,
                            qualify=self.qualify, account_namespace=self.account_namespace)
            if command != "start":
                run.recover(self.reader.batches)
            if command in ("start", "resume", "continue"):
                run.start()


class ResearchRun:
    def __init__(self, grant, inputs, config, catalog, schedule, groups, worker, reviews, invoke, check_stop,
                 *, qualify=None, account_namespace=None):
        self.qualify, self.account_namespace = qualify, account_namespace
        self.grant, self.inputs, self.config, self.catalog = grant, inputs, config, catalog
        self.schedule, self.groups, self.worker, self.reviews = schedule, groups, worker, reviews
        self.invoke, self.check_stop = invoke, check_stop
        self.request = inputs["request"] or {}
        self.business = inputs["business_research_id"]

    def recover(self, batches):
        command = self.inputs["command"]
        scope = recovery_scope(self.grant, self.inputs) if command in ("batch", "prestudy") else None
        if scope:
            if scope["steps"] in (["tag"], ["review"]):
                action = {"tag": self.groups.verify_tags} if scope["steps"] == ["tag"] else {"assess": self.assess}
                return recover_member(self.grant, scope, read=self.groups.read, check_stop=self.check_stop, **action)
            if scope["parent_research_id"]:
                child = self.schedule.recovery_child(self.grant, scope["batch_id"])
                if not child:
                    raise TaskStorageError("RECOVERY_TARGET_CHANGED")
                return self.finish_child(*child)
        offset = 0
        while True:
            rows = batches(self.grant.task_id, offset=offset, limit=100)["rows"]
            for batch in rows:
                if scope:
                    if scope["batch_id"] != batch["batch_id"]:
                        continue
                    check_position(scope, batch)
                    return self.finish_position(batch, scope)
                if command == "intent":
                    recover_intent(self.grant, batch, self.inputs["target"], read=self.groups.read,
                                   submit=self.groups.submit, reconcile=self.worker.reconcile, check_stop=self.check_stop)
                elif command == "attribution":
                    if batch["status"] == "completed" and batch["attribution"] in ("pending", "partial", "unresolved"):
                        self.attribute(batch)
                elif command in ("resume", "continue"):
                    self.resume_regular(batch)
            if len(rows) < 100:
                if scope:
                    raise TaskStorageError("RECOVERY_TARGET_CHANGED")
                return
            offset += len(rows)

    def finish_position(self, batch, scope):
        if scope["steps"] == ["attribution", "settle"] and batch["status"] == "completed":
            return self.finish_regular(batch)
        if batch["status"] not in {"running", "pending"}:
            raise TaskStorageError("RECOVERY_TARGET_CHANGED")
        if self.inputs["mode"] in ("super", "optimization"):
            if len(batch["groups"]) != 1:
                raise TaskStorageError("NATIVE_READBACK_REQUIRED")
            current = self.schedule.native_action(self.grant, batch, action="resume", dispatch_id=_id())
            return self.finish_native(current, self.collect(batch["groups"][0]))
        if self.inputs["command"] == "prestudy":
            return self.probes(self.schedule.redispatch(self.grant, batch, dispatch_id=_id()))
        self.finish_siblings(batch)
        return recover_batch(self.grant, batch, generation=self.schedule.generation, redispatch=self.schedule.redispatch,
                             collect=self.collect, assess=self.assess, close=self.close_regular)

    def finish_siblings(self, batch):
        return recover_remaining_results(self.grant, batch, read=self.groups.read,
                                         complete_group=self.worker.complete_group, check_stop=self.check_stop,
                                         assess=self.assess)

    def resume_regular(self, batch):
        if batch["status"] == "completed":
            return self.finish_regular(batch)
        if batch["status"] in {"failed", "stopped"}:
            return
        limit = self.inputs["expression_limit"]
        if batch["status"] == "reserved":
            remaining = None if limit is None else max(0, limit - self.schedule.cursor(self.grant)["charged"])
            return self.regular(batch, self.schedule.freeze_scope(self.grant), remaining)
        self.finish_siblings(batch)
        current = self.schedule.redispatch(self.grant, batch, dispatch_id=_id())
        for key in current["groups"]:
            if self.groups.read(self.grant.research_id, key)["attempt_id"] is not None:
                self.collect(key)
        remaining = None if limit is None else max(0, limit - self.schedule.cursor(self.grant)["charged"])
        return self.execute_plan(current, remaining)

    def probes(self, batch=None):
        operation = {"collect": self.collect}
        if batch is None:
            batch = self.schedule.prestudy(self.grant, batch_id=_id(), dispatch_id=_id(), platform_run_id=_id())
            operation = {"simulate": self.simulate}
        return execute_probes(self.grant, batch, facts=self.groups.context(self.grant, batch), config=self.config,
                              plan=self.inputs["plan"], limit=self.inputs["expression_limit"], namespace=self.account_namespace(),
                              claim_probe=self.groups.claim_probe, close_probe=self.groups.close_probe,
                              complete=self.schedule.complete, change=self.schedule.change, check_stop=self.check_stop,
                              **operation)

    def start(self):
        self.check_stop()
        mode = self.inputs["mode"]
        if mode in ("field_prestudy", "super", "optimization"):
            self.prepare_catalogs()
            return self.probes() if mode == "field_prestudy" else self.native()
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

    def execute_plan(self, batch, remaining):
        existing = set(batch["groups"])

        def process(settings, group):
            key = group["key"]
            if key in existing:
                packet = self.groups.read(self.grant.research_id, key)
                if packet.get("abandoned"):
                    raise TaskStorageError("BATCH_ABANDONED")
                self.worker.resume_unsent(self.grant, batch, packet)
                return self.collect(key)
            return self.simulate(batch, settings, group["variants"], group_key=key)

        def decisions_at(position):
            return BatchDecisions(self.worker, self.grant, batch, self.business, self.invoke, position=position)

        planned = sealed_groups(self.grant, batch, remaining, request=self.request, config=self.config,
                                generation=self.schedule.generation, checkpoint=self.schedule.generation_progress,
                                context=self.groups.context, decisions_at=decisions_at, check_stop=self.check_stop)
        pending, order, results = set(), [], {}
        with ThreadPoolExecutor(max_workers=self.inputs["slots"]) as pool:
            for settings, group in planned:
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
        self.close_regular(batch, len(peers), packets=packets)

    def attribute(self, batch, *, packets=None):
        pending = self.schedule.attributions(self.grant, batch)
        if not pending:
            return
        if packets is None:
            packets = [self.groups.read(self.grant.research_id, key) for key in batch["groups"]]
        checked = {part["position_key"]: part for packet in packets for part in verified_readback(packet)["parts"]}
        if (len({part["position_key"] for part in pending}) != len(pending)
                or any(checked.get(part["position_key"]) != part for part in pending)):
            raise TaskStorageError("GROUP_MEMBER_MISMATCH")
        identity = DecisionIdentity.for_research(self.business, dataset_id=batch["dataset_id"])
        for part in pending:
            request = DecisionRequest.create("attribute_results", {"part": part["manifest"]}, identity=identity)
            current = {**batch, "launch_id": self.grant.launch_id, "execution_id": self.grant.execution_id}
            self.worker.decide(self.grant, current, request, position=part["position_key"], invoke=self.invoke)

    def close_regular(self, batch, count, *, packets=None):
        report = {"generation_complete": True,
                  "generation_outcome": "admitted_families" if count else "no_selected_hypothesis"}
        closed = self.schedule.complete(self.grant, batch, cursor=count, report=report)
        self.finish_regular(closed, packets=packets)

    def finish_regular(self, closed, *, packets=None):
        if self.inputs["command"] == "batch" and (self.inputs.get("scope") or {}).get("steps") != ["attribution", "settle"]:
            return
        if closed["attribution"] in ("pending", "partial", "unresolved"):
            self.attribute(closed, packets=packets)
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
                            self.worker, self.reviews, self.invoke, self.check_stop,
                            qualify=self.qualify, account_namespace=self.account_namespace)
        batches = state["child_batches"]
        if batches:
            batch = batches[0]
            if batch["status"] != "completed":
                current = self.schedule.native_action(grant, batch, action="resume", dispatch_id=_id())
                if current["groups"]:
                    key, = current["groups"]
                    original = self.groups.read(grant.research_id, key)
                    if original.get("abandoned"):
                        raise TaskStorageError("BATCH_ABANDONED")
                    self.worker.resume_unsent(grant, current, original)
                    child.finish_native(current, child.collect(key))
                    return
                child.native_iteration(current)
            else:
                self.schedule.complete_scope(grant, batch)
        else:
            child.native()

    def finish_child(self, grant, item):
        # This grant has no authority to open a new branch, run a model or submit a group.
        batch = item["batch"]
        check_position(self.inputs["scope"], batch)
        if (batch["batch_id"] != self.inputs["target"] or len(batch["groups"]) != 1
                or grant.research_id != item["research_id"]):
            raise TaskStorageError("NATIVE_READBACK_REQUIRED")
        if batch["status"] == "completed":
            return self.schedule.complete_scope(grant, batch)
        request = dict(source_alpha_id=item["source_alpha_id"], selection_reason="existing_branch")
        inputs = dict(self.inputs, workflow="optimization", mode="optimization", request=request,
                      business_research_id=item["business"])
        child = ResearchRun(grant, inputs, self.config, self.catalog, self.schedule, self.groups,
                            self.worker, self.reviews, None, self.check_stop, qualify=self.qualify,
                            account_namespace=self.account_namespace)
        current = self.schedule.native_action(grant, batch, action="resume", dispatch_id=_id())
        child.finish_native(current, child.collect(batch["groups"][0]))

    def simulate(self, batch, settings, variants, **options):
        self.check_stop()
        key = options.pop("group_key", None) or _id()
        self.worker.submit_new(self.grant, batch, group_key=key, settings=settings, variants=variants, **options)
        return self.collect(key)

    def collect(self, key):
        deadline = monotonic() + self.config["exec"]["multisim_wait_threshold_s"]
        while True:
            packet = self.worker.complete_group(self.grant, key)
            if packet["status"] == "READ_BACK":
                return packet
            if packet["attempt_status"] in ("SUBMITTING", "UNKNOWN") and not packet["location"]:
                reason = "ORIGINAL_SENDER_PROOF_REQUIRED" if not packet["marker_id"] else "PLATFORM_ACK_REQUIRED"
                raise TaskStorageError(reason)
            if packet["attempt_status"] != "SUBMITTED" or monotonic() >= deadline:
                raise TaskStorageError("SIMULATION_RECONCILIATION_REQUIRED")
            self.check_stop()
            sleep(min(2, max(0, deadline - monotonic())))

    def assess(self, packet, contenders=(), *, member_no=None):
        results = []
        for row in verified_readback(packet)["results"]:
            if member_no is not None and row["member_no"] != member_no:
                continue
            peers = set(contenders)
            if packet["kind"] == "regular":
                if packet["case_peers"] is None:
                    raise TaskStorageError("CASE_PEER_EVIDENCE_REQUIRED")
                peers.update(packet["case_peers"])
            peers = sorted(peers - {row["alpha_id"]})
            results.append(self.reviews.first(
                packet, row["member_no"], review_id=uuid5(UUID(row["result_id"]), "initial-review"),
                collect=self.qualify, peers=peers, active=self.check_stop))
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
            if self.reviews.requires_attention(assessment):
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
        evidence = dict(self.schedule.native_evidence(grant, batch))
        frozen = evidence.pop("frozen_source", None)
        if ((source is None) != (frozen is None)
                or source is not None and source_properties_digest(source) != source_properties_digest(frozen)):
            raise TaskStorageError("OPTIMIZATION_SOURCE_CHANGED")
        source = frozen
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
            self.schedule.native_action(self.grant, batch, action="after", branch_id=packet["branch_id"],
                                        source=self.source())
        assessment = self.assess(packet)[0]
        closed = self.schedule.complete(self.grant, batch, cursor=0, report={"review": assessment["review_id"]})
        if self.request.get("selection_reason"):
            self.schedule.complete_scope(self.grant, closed)
        return assessment
