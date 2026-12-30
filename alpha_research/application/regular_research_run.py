"""Regular scope, generation, attribution and the selected independent branch."""

from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from functools import partial
from uuid import uuid4

from alpha_research.agents.decisions import DecisionIdentity, DecisionRequest
from alpha_research.application.database_model import BatchDecisions
from alpha_research.application.native_research_run import NativeResearchRun
from alpha_research.application.recover_batch import check_position, recover_batch, recover_remaining_results
from alpha_research.application.regular_feedback import RegularFeedback
from alpha_research.application.regular_generation import sealed_groups
from alpha_research.application.task_actions import FULL_RESEARCH_COMMANDS
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.state.fingerprint import fingerprint_json


class RegularResearchRun:
    def __init__(self, grant, inputs, config, *, catalog, schedule, results, assess, check_stop,
                 submission=None, evaluate=None, read_decision=None, knowledge=None):
        self.grant, self.inputs, self.config = grant, inputs, config
        self.request = inputs["request"] or {}
        self.business = inputs["business_research_id"]
        self.catalog, self.schedule, self.results = catalog, schedule, results
        self.assess, self.check_stop = assess, check_stop
        self.submission, self.evaluate = submission, evaluate
        self.knowledge = knowledge
        self.feedback = RegularFeedback(grant, self.business, self.request.get("objective"),
                                        read_group=results.read, read_decision=read_decision, check_stop=check_stop)

    def start(self):
        self.check_stop()
        if self.inputs["command"] == "start":
            self.catalog.regular(self.request)
        scope = self.schedule.freeze_scope(self.grant)
        if not scope["items"]:
            # The scope transaction has already retained the empty catalog and its proof.
            raise TaskStorageError("REGULAR_SCOPE_UNRESOLVED")
        while True:
            self.check_stop()
            cursor = self.schedule.cursor(self.grant)
            if not cursor["more"]:
                return
            limit = self.inputs["expression_limit"]
            remaining = None if limit is None else limit - cursor["charged"]
            if remaining is not None and remaining <= 0:
                raise TaskStorageError("EXPRESSION_LIMIT_REACHED")
            batch = self.schedule.reserve(self.grant, batch_id=uuid4().hex)
            self.regular(batch, scope, remaining)

    def regular(self, position, scope, remaining):
        grant = self.grant
        self.catalog.prepare_catalogs()
        item = position if position["combination_id"] else scope["items"][(position["attempt_no"] - 1) % len(scope["items"])]
        case_key = position["combination_id"] or position["batch_id"]
        if self.inputs["mode"] == "case":
            case_key = fingerprint_json([grant.research_id, *(item[k] for k in ("region", "delay", "universe", "dataset_id", "category"))])
        batch = self.schedule.dispatch_selected(grant, position, dispatch_id=uuid4().hex, select_fields=lambda: self.catalog.pool(item),
                                                case_key=case_key, platform_run_id=case_key)
        self.execute_plan(batch, remaining)

    def execute_plan(self, batch, remaining):
        existing = set(batch["groups"])

        def process(settings, group):
            key = group["key"]
            if key in existing:
                packet = self.results.read(self.grant.research_id, key)
                if packet.get("abandoned"):
                    raise TaskStorageError("BATCH_ABANDONED")
                self.submission.resume_unsent(self.grant, batch, packet)
                return self.results.collect(self.grant, key)
            return self.submission.simulate(self.grant, batch, settings, group["variants"], group_key=key)

        def decisions_at(position):
            return BatchDecisions(self.evaluate, self.grant, batch, self.business, position=position)

        planned = sealed_groups(self.grant, batch, remaining, request=self.request, config=self.config,
                                generation=self.schedule.generation, checkpoint=self.schedule.generation_progress,
                                history=self.feedback.snapshot, knowledge=self.knowledge,
                                context=self.results.context, decisions_at=decisions_at, check_stop=self.check_stop)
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
            self.evaluate(self.grant, current, request, position=position)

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
        if self.inputs["command"] in FULL_RESEARCH_COMMANDS:
            self.feedback.remember(closed)
        if closed["dataset_ready"]:
            review = self.schedule.complete_scope(self.grant, closed)
            self.review_dataset(closed, review)
        elif closed["regular_scope_ready"] and not closed["case_closed"]:
            self.schedule.complete_scope(self.grant, closed)

    def review_dataset(self, closed, state):
        if self.inputs["command"] not in FULL_RESEARCH_COMMANDS:
            return
        if "context" in state:
            context = state["context"]
            identity = DecisionIdentity.for_research(self.business, dataset_id=context["dataset_id"])
            request = DecisionRequest.create("review_dataset_results", context, identity=identity)
            scope = dict(research_id=self.grant.research_id, execution_id=self.grant.execution_id, launch_id=self.grant.launch_id)
            self.evaluate(self.grant, scope, request, position=state["position"])
            state = self.schedule.dataset_selection(self.grant, closed)
        decision = state["decision"]
        if decision["branch"] != "authorized" or state["child_status"] == "completed":
            return
        source = decision["selection"]
        business = "optimization:" + decision["subtask_id"]
        grant = self.schedule.open_child(self.grant, dict(closed, batch_id=source["batch_id"]),
                                         result_id=source["result_id"], business_id=business, iterations=1)
        request = dict(objective=self.request["objective"], source_alpha_id=source["alpha_id"],
                       dataset_id=decision["dataset_id"], selection_reason=decision["selection_reason"])
        self._child_run(grant, request, business).run_child(state["child_batches"])

    def _child_run(self, grant, request, business):
        inputs = dict(self.inputs, mode="optimization", workflow="optimization", request=request,
                      business_research_id=business)
        return NativeResearchRun(grant, inputs, self.config, catalog=self.catalog, schedule=self.schedule,
                                 results=self.results, assess=self.assess, check_stop=self.check_stop,
                                 submission=self.submission, evaluate=self.evaluate)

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
                             collect=partial(self.results.collect, self.grant), assess=self.assess,
                             close=self.close_regular)

    def finish_siblings(self, batch):
        return recover_remaining_results(self.grant, batch, read=self.results.read,
                                         complete_group=self.results.complete_group, check_stop=self.check_stop,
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
        current = self.schedule.redispatch(self.grant, batch, dispatch_id=uuid4().hex)
        for key in current["groups"]:
            if self.results.read(self.grant.research_id, key)["attempt_id"] is not None:
                self.results.collect(self.grant, key)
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
        child = self._child_run(grant, request, item["business"])
        child.recover_position(batch, self.inputs["scope"])
