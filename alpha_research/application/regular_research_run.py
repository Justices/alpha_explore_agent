"""Regular scope, generation, attribution and the selected independent branch."""

from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

from alpha_research.agents.decisions import DecisionIdentity, DecisionRequest
from alpha_research.application.database_proposals import BatchDecisions
from alpha_research.application.native_research_run import NativeResearchRun
from alpha_research.application.recover_batch import check_position, recover_batch, recover_remaining_results
from alpha_research.application.regular_feedback import RegularFeedback
from alpha_research.application.regular_generation import sealed_groups
from alpha_research.application.research_execution import ResearchExecution, new_id
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.state.fingerprint import fingerprint_json


class RegularResearchRun(ResearchExecution):
    def __init__(self, *args, read_decision=None, knowledge=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.knowledge = knowledge
        self.feedback = RegularFeedback(self.grant, self.business, self.request.get("objective"),
                                        read_group=self.groups.read, read_decision=read_decision,
                                        check_stop=self.check_stop)

    def start(self):
        self.check_stop()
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
            batch = self.schedule.reserve(self.grant, batch_id=new_id())
            self.regular(batch, scope, remaining)

    def regular(self, position, scope, remaining):
        grant = self.grant
        self.prepare_catalogs()
        item = position if position["combination_id"] else scope["items"][(position["attempt_no"] - 1) % len(scope["items"])]
        case_key = position["combination_id"] or position["batch_id"]
        if self.inputs["mode"] == "case":
            case_key = fingerprint_json([grant.research_id, *(item[k] for k in ("region", "delay", "universe", "dataset_id", "category"))])
        batch = self.schedule.dispatch_selected(grant, position, dispatch_id=new_id(), select_fields=lambda: self.catalog.pool(item),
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
                                history=self.feedback.snapshot, knowledge=self.knowledge,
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
        current = {**batch, "launch_id": self.grant.launch_id, "execution_id": self.grant.execution_id}
        for position, request in self.feedback.requests(current, pending, packets):
            self.worker.decide(self.grant, current, request, position=position, invoke=self.invoke)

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
            if self.schedule.attributions(self.grant, closed):
                raise TaskStorageError("ATTRIBUTION_OUTSTANDING")
            closed = {**closed, "attribution": "complete"}
        if self.inputs["command"] in ("start", "resume", "continue"):
            self.feedback.remember(closed)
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
        child = NativeResearchRun(grant, inputs, self.config, self.catalog, self.schedule, self.groups,
                                  self.worker, self.reviews, self.invoke, self.check_stop,
                                  qualify=self.qualify, account_namespace=self.account_namespace)
        batches = state["child_batches"]
        if batches:
            batch = batches[0]
            if batch["status"] != "completed":
                current = self.schedule.native_action(grant, batch, action="resume", dispatch_id=new_id())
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

    def recover_position(self, batch, scope):
        if scope is None:
            if self.inputs["command"] == "attribution":
                if batch["status"] == "completed" and batch["attribution"] in ("pending", "partial", "unresolved"):
                    self.attribute(batch)
                return
            return self.resume_regular(batch)
        if scope["parent_research_id"]:
            child = self.schedule.recovery_child(self.grant, scope["batch_id"])
            if not child:
                raise TaskStorageError("RECOVERY_TARGET_CHANGED")
            return self.finish_child(*child)
        if scope["steps"] == ["attribution", "settle"] and batch["status"] == "completed":
            return self.finish_regular(batch)
        if batch["status"] not in {"running", "pending"}:
            raise TaskStorageError("RECOVERY_TARGET_CHANGED")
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
        current = self.schedule.redispatch(self.grant, batch, dispatch_id=new_id())
        for key in current["groups"]:
            if self.groups.read(self.grant.research_id, key)["attempt_id"] is not None:
                self.collect(key)
        remaining = None if limit is None else max(0, limit - self.schedule.cursor(self.grant)["charged"])
        return self.execute_plan(current, remaining)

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
        child = NativeResearchRun(grant, inputs, self.config, self.catalog, self.schedule, self.groups,
                                  self.worker, self.reviews, None, self.check_stop, qualify=self.qualify,
                                  account_namespace=self.account_namespace)
        current = self.schedule.native_action(grant, batch, action="resume", dispatch_id=new_id())
        child.finish_native(current, child.collect(batch["groups"][0]))
