"""BRAIN-native Super and independent source optimization."""

from uuid import UUID, uuid4, uuid5

from alpha_research.application.database_model import BatchDecisions
from alpha_research.application.research_proposals import native_proposal
from alpha_research.application.research_requests import scope_constraint
from alpha_research.domain.optimization import source_properties_digest
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.simulation.settings import to_platform_settings


def decide_native_iteration(assessment):
    """Only a definitive failure or a non-preferred Candidate permits another round."""
    if assessment.get("preferred_status") == "PREFERRED":
        return False
    if assessment.get("candidate_status") == "CANDIDATE":
        return assessment.get("preferred_status") == "NOT_PREFERRED"
    return assessment.get("candidate_status") in {
        "METRICS_FAILED", "RA_FAILED", "CORR_REJECTED", "PLATFORM_CHECK_FAILED", "BELOW_THRESHOLD"}


class NativeResearchRun:
    def __init__(self, grant, inputs, config, *, catalog, schedule, results, assess, check_stop,
                 submission=None, evaluate=None):
        self.grant, self.inputs, self.config = grant, inputs, config
        self.request = inputs["request"] or {}
        self.catalog, self.schedule, self.results = catalog, schedule, results
        self.assess, self.check_stop = assess, check_stop
        self.submission, self.evaluate = submission, evaluate

    def start(self):
        self.check_stop()
        self.catalog.prepare_catalogs()
        return self.native()

    def run_child(self, batches):
        """Only the authorized full Campaign can open or resume an optimization iteration."""
        if not batches:
            return self.native()
        batch, = batches
        if batch["status"] == "completed":
            return self.schedule.complete_scope(self.grant, batch)
        current = self.schedule.native_action(self.grant, batch, action="resume", dispatch_id=uuid4().hex)
        if not current["groups"]:
            return self.native_iteration(current)
        key, = current["groups"]
        original = self.results.read(self.grant.research_id, key)
        if original.get("abandoned"):
            raise TaskStorageError("BATCH_ABANDONED")
        self.submission.resume_unsent(self.grant, current, original)
        return self.finish_native(current, self.results.collect(self.grant, key))

    def recover_position(self, batch, scope):
        if (not scope or scope["research_id"] != self.grant.research_id
                or batch["status"] not in {"running", "pending"}
                or len(batch["groups"]) != 1):
            raise TaskStorageError("NATIVE_READBACK_REQUIRED")
        current = self.schedule.native_action(self.grant, batch, action="resume", dispatch_id=uuid4().hex)
        return self.finish_native(current, self.results.collect(self.grant, batch["groups"][0]))

    def source(self):
        return self.catalog.source(self.request["source_alpha_id"], self.inputs["region"])

    def native(self):
        grant = self.grant
        while self.schedule.cursor(grant)["more"]:
            self.check_stop()
            assessment = self.native_iteration()
            if self.request.get("selection_reason") or not decide_native_iteration(assessment):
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
            batch = self.schedule.start_native(grant, batch_id=uuid4().hex, run_id=uuid4().hex, dispatch_id=uuid4().hex,
                                               platform_batch_id=uuid4().hex, source=source, field_version=version,
                                               fields=fields, inputs=inputs)
        evidence = dict(self.schedule.native_evidence(grant, batch))
        frozen = evidence.pop("frozen_source", None)
        if ((source is None) != (frozen is None)
                or source is not None and source_properties_digest(source) != source_properties_digest(frozen)):
            raise TaskStorageError("OPTIMIZATION_SOURCE_CHANGED")
        source = frozen
        facts = self.results.context(grant, batch)
        decisions = BatchDecisions(self.evaluate, grant, batch, self.inputs["business_research_id"])
        proposal, settings, variant = native_proposal(decisions, self.request, facts, source, evidence)
        branch = None
        if source:
            branch = uuid5(UUID(batch["batch_id"]), "optimization-branch").hex
            parts = ({"regular": variant["expression"]} if source["type"] == "REGULAR"
                     else {k: variant[k] for k in ("selection", "combo")})
            payload = {"type": source["type"], "settings": to_platform_settings(settings), **parts}
            self.schedule.native_action(grant, batch, action="before", branch_id=branch, source=self.source(),
                                        proposal={**proposal, "payload": payload})
        packet = self.submission.simulate(grant, batch, settings, [variant], branch_id=branch)
        return self.finish_native(batch, packet)

    def finish_native(self, batch, packet):
        if packet["kind"] == "optimization" and not packet["source_checked"]:
            self.schedule.native_action(self.grant, batch, action="after", branch_id=packet["branch_id"],
                                        source=self.source())
        assessment = self.assess(packet)[0]
        closed = self.schedule.complete(self.grant, batch, cursor=0, report={"review": assessment["review_id"]})
        if self.request.get("selection_reason"):
            self.schedule.complete_scope(self.grant, closed)
        return assessment
