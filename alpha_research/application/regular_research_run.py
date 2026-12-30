"""Regular campaign, case and batch orchestration; no native or diagnostic policy."""

from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

from alpha_research.agents.decisions import DecisionIdentity, DecisionRequest
from alpha_research.application.database_proposals import BatchDecisions, regular_proposal, regular_settings
from alpha_research.application.research_execution import ResearchExecution, new_id
from alpha_research.application.native_research_run import NativeResearchRun
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.workflows.regular.contracts import FIXED_FIELD_PACKET_SIZE


class RegularResearchRun(ResearchExecution):
    def __init__(self, *args, knowledge=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.knowledge = knowledge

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
            evidence = self.schedule.consume_fields(grant, batch)
            knowledge = {"status": "NOT_FOUND", "items": [], "advisory_only": True}
            if evidence and self.knowledge is not None:
                knowledge = self.knowledge(scope=batch, dataset_id=facts["dataset_id"],
                                           fields=facts["fields"], profiles=evidence)
            seed = self.schedule.generation_progress(grant, batch, offset=-1, checkpoint={
                "policy": "field_packets_10_v1", "pool_id": facts["pool_id"], "budget": remaining,
                "settings_id": facts["settings_id"], "operators_id": facts["operators_id"],
                "evidence": evidence, "knowledge_contract": "regular_advisory_v1", "knowledge": knowledge})
        if any(seed[k] != facts[k] for k in ("pool_id", "settings_id", "operators_id")):
            raise TaskStorageError("GENERATION_INPUTS_CHANGED")
        remaining = seed["budget"]
        segments = {s["offset"]: s for s in progress["segments"]}
        groups = []
        choices = BatchDecisions(self.worker, grant, batch, self.business, self.invoke, position="settings")
        settings = (segments[0]["settings"] if segments else
                    regular_settings(self.config, self.request["objective"], choices, batch, facts))
        for offset in range(0, len(facts["fields"]), FIXED_FIELD_PACKET_SIZE):
            self.check_stop()
            part = segments.get(offset)
            if part is None:
                fields = facts["fields"][offset:offset + FIXED_FIELD_PACKET_SIZE]
                decisions = BatchDecisions(self.worker, grant, batch, self.business, self.invoke, position=f"fields:{offset}")
                # Old seeds re-create exactly their original model context.
                options = {}
                if seed.get("knowledge_contract") == "regular_advisory_v1":
                    options["knowledge"] = seed["knowledge"]
                families, rejected = regular_proposal(decisions, self.request, facts, settings, fields=fields,
                                                      evidence=seed["evidence"], remaining=remaining, **options)
                part = self.schedule.generation_progress(grant, batch, offset=offset, checkpoint={
                    "offset": offset, "next": offset + len(fields), "fields": [f["id"] for f in fields],
                    "settings": settings, "calls": decisions.calls, "unselected": rejected,
                    "groups": [{"key": new_id(), "variants": rows} for rows in families]})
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
        child = NativeResearchRun(grant, inputs, self.config, self.catalog, self.schedule, self.groups,
                            self.worker, self.reviews, self.invoke, self.check_stop)
        batches = state["child_batches"]
        if batches:
            batch = batches[0]
            if batch["status"] != "completed":
                current = self.schedule.native_action(grant, batch, action="resume", dispatch_id=new_id())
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


    def recover(self, batch):
        command, target = self.inputs["command"], self.inputs["target"]
        if command == "batch" and batch["batch_id"] != target:
            return
        if command == "attribution" and batch["status"] != "completed":
            return
        if batch["status"] == "completed":
            if command == "attribution":
                if batch["attribution"] in ("pending", "partial", "unresolved"):
                    self.attribute(batch)
            elif command in ("batch", "resume", "continue"):
                self.finish_regular(batch)
            return
        if command == "batch":
            current = self.schedule.redispatch(self.grant, batch, dispatch_id=new_id())
            plan = self.schedule.generation(self.grant, current)
            if not plan or set(current["groups"]) != {g["key"] for g in plan["groups"]}:
                raise TaskStorageError("INCOMPLETE_GENERATION")
            packets = [self.collect(g["key"]) for g in plan["groups"]]
            peers = [row["alpha_id"] for packet in packets for row in packet["results"]]
            for packet in packets:
                self.assess(packet, peers)
            return self.close_regular(current, len(peers))
        if command not in ("resume", "continue"):
            return self.recover_original_groups(batch)
        if batch["status"] == "reserved":
            cursor = self.schedule.cursor(self.grant)
            limit = self.inputs["expression_limit"]
            self.regular(batch, self.schedule.freeze_scope(self.grant),
                         None if limit is None else max(0, limit - cursor["charged"]))
            return
        if self.inputs["mode"] == "campaign":
            current = self.schedule.redispatch(self.grant, batch, dispatch_id=new_id())
            for key in current["groups"]:
                packet = self.groups.read(self.grant.research_id, key)
                if packet["attempt_id"] is not None:
                    self.collect(key)
            limit = self.inputs["expression_limit"]
            remaining = None if limit is None else max(0, limit - self.schedule.cursor(self.grant)["charged"])
            self.execute_plan(current, remaining)
