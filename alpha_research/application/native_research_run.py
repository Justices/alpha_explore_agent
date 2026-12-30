"""Coordinate one native variant per iteration, including selected Campaign sources."""

from uuid import UUID, uuid4, uuid5

from alpha_research.application.database_model import BatchDecisions
from alpha_research.application.recover_batch import check_position
from alpha_research.application.research_proposals import native_proposal
from alpha_research.application.research_requests import scope_constraint
from alpha_research.domain.task_execution import ResearchExit, TaskStorageError
from alpha_research.simulation.matching import SETTING_KEYS
from alpha_research.simulation.members import readback_metrics
from alpha_research.simulation.settings import simulation_payload
from alpha_research.workflows.optimization.source import require_source_unchanged


def decide_native_iteration(assessment, *, iteration, limit, child, recovery_only):
    """Only a definitive failure or a non-preferred Candidate permits another round."""
    candidate, preferred = assessment.get("candidate_status"), assessment.get("preferred_status")
    retryable = (candidate == "CANDIDATE" and preferred == "NOT_PREFERRED" or
                 candidate in {"METRICS_FAILED", "RA_FAILED", "CORR_REJECTED", "PLATFORM_CHECK_FAILED",
                               "BELOW_THRESHOLD"} and preferred == "NOT_CANDIDATE")
    action = "stop"
    if preferred == "PREFERRED":
        reason = "PREFERRED"
    elif not retryable:
        reason = preferred if candidate == "CANDIDATE" else candidate
    elif recovery_only:
        reason = "RECOVERY_ONLY"
    elif child:
        reason = "CHILD_COMPLETE"
    elif iteration >= limit:
        reason = "ITERATION_LIMIT"
    else:
        action = "continue"
        reason = preferred if candidate == "CANDIDATE" else candidate
    return {"action": action, "reason": reason or "UNKNOWN_REVIEW",
            "candidate_status": candidate, "preferred_status": preferred}


class NativeResearchRun:
    def __init__(self, grant, inputs, config, *, catalog, schedule, results, assess, check_stop,
                 submission=None, evaluate=None):
        self.grant, self.inputs, self.config = grant, inputs, config
        self.request = inputs["request"] or {}
        self.child = bool(inputs.get("parent_research_id"))
        self.catalog, self.schedule, self.results = catalog, schedule, results
        self.assess, self.check_stop = assess, check_stop
        self.submission, self.evaluate = submission, evaluate

    def start(self):
        self.check_stop()
        self.catalog.prepare_catalogs()
        while True:
            self.check_stop()
            cursor = self.schedule.cursor(self.grant)
            if cursor.get("research_stop"):
                return ResearchExit.from_stop(cursor["research_stop"])
            if not cursor["more"]:
                return ResearchExit()
            limit = self.inputs.get("expression_limit")
            if limit is not None and cursor["charged"] >= limit:
                raise TaskStorageError("EXPRESSION_LIMIT_REACHED")
            decision = self.native_iteration()
            if decision.get("research_stop"):
                return ResearchExit.from_stop(decision["research_stop"])
            if decision["action"] != "continue":
                return ResearchExit(decision["reason"])

    def run_child(self, batches):
        """Full Campaign authority can resume the selected branch, including unsent work."""
        if not self.child or self.submission is None:
            raise TaskStorageError("RECOVERY_AUTHORIZATION_REQUIRED")
        self.check_stop()
        if not batches:
            return self.start()
        batch, = batches
        if batch["status"] == "completed":
            return self.schedule.complete_scope(self.grant, batch)
        current = self.schedule.native_action(self.grant, batch, action="resume", dispatch_id=uuid4().hex)
        if not current["groups"]:
            return self.native_iteration(current)
        key, = current["groups"]
        original = self.results.read(self.grant.research_id, key)
        self._check_group(current, original)
        if original.get("abandoned"):
            raise TaskStorageError("BATCH_ABANDONED")
        if original["attempt_id"] is None and original["status"] in ("PUBLISHED", "PREPARED"):
            self.source(current)
            self.submission.resume_unsent(self.grant, current, original)
        return self.finish_native(current, self.results.collect(self.grant, key))

    def recover_position(self, batch, scope):
        """Targeted recovery cannot open a new branch, invoke a model or send a group."""
        if (not scope or scope["research_id"] != self.grant.research_id
                or scope["parent_research_id"] != self.inputs.get("parent_research_id")
                or len(batch["groups"]) != 1):
            raise TaskStorageError("NATIVE_READBACK_REQUIRED")
        check_position(scope, batch)
        if self.child and scope["steps"] == ["settle"]:
            if batch["status"] != "completed":
                raise TaskStorageError("RECOVERY_TARGET_CHANGED")
            return self.schedule.complete_scope(self.grant, batch)
        if batch["status"] not in {"running", "pending"}:
            raise TaskStorageError("NATIVE_READBACK_REQUIRED")
        current = self.schedule.native_action(self.grant, batch, action="resume", dispatch_id=uuid4().hex)
        return self.finish_native(current, self.results.collect(self.grant, batch["groups"][0]))

    def source(self, batch=None):
        source = self.catalog.source(self.request["source_alpha_id"], self.inputs["region"])
        if batch is not None:
            require_source_unchanged(source, batch["source_properties_sha"])
        elif not self.child:
            require_source_unchanged(source, self.inputs["configuration"]["properties_sha"])
        return source

    def _open_iteration(self, source):
        version, fields = None, ()
        evidence = {}
        inputs = {"request": self.request, "evidence": evidence}
        scope = self.config.get("scope") or {}
        fixed = {k: v for k, v in scope.items() if v is not None and k not in {
            "dataset_id", "category", "is_start", "is_end"}}
        if source:
            settings = source["settings"]
            for key, value in fixed.items():
                wire = SETTING_KEYS.get(key, key)
                if settings.get(wire, settings.get(key)) != value:
                    raise ValueError(f"Source conflicts with configured {key}")
            inputs["scope"] = dict(instrument_type=settings.get("instrumentType", "EQUITY"),
                                   region=settings["region"], delay=settings["delay"], universe=settings["universe"])
            evidence["source_diagnosis"] = {"metrics": readback_metrics(source),
                                            "checks": (source.get("is") or {}).get("checks")}
        elif fixed:
            evidence["fixed_settings"] = fixed
        if source and source["type"] == "REGULAR":
            dataset = scope_constraint(self.request.get("dataset_id"), scope.get("dataset_id"), "Dataset")
            version, fields = self.catalog.source_fields(source, dataset_id=dataset)
        else:
            delay = source["settings"]["delay"] if source else self.request.get("delay")
            evidence.update(self.catalog.super_scope(self.inputs["region"], delay))
        return self.schedule.start_native(
            self.grant, batch_id=uuid4().hex, run_id=uuid4().hex, dispatch_id=uuid4().hex,
            platform_batch_id=uuid4().hex, source=source, field_version=version, fields=fields, inputs=inputs)

    def native_iteration(self, batch=None):
        grant = self.grant
        source = self.source(batch) if self.inputs["workflow"] == "optimization" else None
        if batch is None:
            batch = self._open_iteration(source)
            if batch.get("research_stop"):
                return {"action": "stop", "research_stop": batch["research_stop"]}
        evidence = dict(self.schedule.native_evidence(grant, batch))
        frozen = evidence.pop("frozen_source", None)
        if source:
            require_source_unchanged(frozen, batch["source_properties_sha"])
        elif frozen is not None:
            raise TaskStorageError("UNEXPECTED_OPTIMIZATION_SOURCE")
        facts = self.results.context(grant, batch)
        decisions = BatchDecisions(self.evaluate, grant, batch, self.inputs["business_research_id"])
        proposal, settings, variant = native_proposal(
            decisions, self.request, facts, frozen, evidence, stopped=self.check_stop)
        branch = None
        if frozen:
            branch = uuid5(UUID(batch["batch_id"]), "optimization-branch").hex
            payload = simulation_payload(frozen["type"], settings, variant)
            self.check_stop()
            self.schedule.native_action(grant, batch, action="before", branch_id=branch, source=self.source(batch),
                                        proposal={**proposal, "payload": payload})
        packet = self.submission.simulate(grant, batch, settings, [variant], branch_id=branch)
        return self.finish_native(batch, packet)

    def _check_group(self, batch, packet):
        if (packet["research_id"] != self.grant.research_id or packet["batch_id"] != batch["batch_id"]
                or batch["groups"] and batch["groups"] != [packet["group_key"]]
                or packet["kind"] != self.inputs["workflow"] or len(packet["group"]["members"]) != 1
                or packet["group"]["origin_alpha_id"] != self.request.get("source_alpha_id")):
            raise TaskStorageError("GROUP_SCOPE_MISMATCH")

    def finish_native(self, batch, packet):
        self._check_group(batch, packet)
        if packet["kind"] == "optimization" and not packet["source_checked"]:
            self.schedule.native_action(self.grant, batch, action="after", branch_id=packet["branch_id"],
                                        source=self.source(batch))
        assessment, = self.assess(packet)
        decision = decide_native_iteration(
            assessment, iteration=batch["attempt_no"], limit=self.request.get("max_iterations", 1),
            child=self.child, recovery_only=self.inputs["command"] == "batch")
        report = {"review": assessment["review_id"], "iteration_decision": decision}
        closed = self.schedule.complete(self.grant, batch, cursor=0, report=report)
        if self.child:
            self.schedule.complete_scope(self.grant, closed)
        if closed.get("research_stop"):
            return dict(decision, action="stop", research_stop=closed["research_stop"])
        return decision
