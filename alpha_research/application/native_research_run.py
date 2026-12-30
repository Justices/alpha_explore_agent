"""BRAIN-native Super and independent source optimization."""

from uuid import UUID, uuid5

from alpha_research.application.database_proposals import BatchDecisions, native_proposal
from alpha_research.application.research_execution import ResearchExecution, new_id
from alpha_research.application.research_requests import scope_constraint
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.simulation.settings import to_platform_settings


class NativeResearchRun(ResearchExecution):
    def start(self):
        self.check_stop()
        self.prepare_catalogs()
        return self.native()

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
            batch = self.schedule.start_native(grant, batch_id=new_id(), run_id=new_id(), dispatch_id=new_id(),
                                               platform_batch_id=new_id(), source=source, field_version=version,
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

    def recover(self, batch):
        command, target = self.inputs["command"], self.inputs["target"]
        if command == "batch" and batch["batch_id"] != target:
            return
        if batch["status"] == "completed" or command == "attribution":
            return
        if command == "batch":
            if len(batch["groups"]) != 1:
                raise TaskStorageError("NATIVE_READBACK_REQUIRED")
            current = self.schedule.native_action(self.grant, batch, action="resume", dispatch_id=new_id())
            return self.finish_native(current, self.collect(batch["groups"][0]))
        if command not in ("resume", "continue"):
            return self.recover_original_groups(batch)
