"""Domain Super aggregate's immutable scope, definition and execution aggregate."""

import json
from dataclasses import dataclass, replace

from alpha_research.domain.native_execution import NativeExecution


@dataclass(frozen=True)
class SuperRun:
    run_id: str
    research_id: str | None
    region: str
    objective: str
    requested_delay: int | None
    allowed_delays: tuple[int, ...]
    schema_json: str
    pool_json: str
    observed_at: str
    platform_record_ref: str
    execution: NativeExecution
    proposal_sha256: str | None = None
    candidate_definition_sha256: str | None = None
    revision: str | None = None
    evidence_origin: str | None = None

    def bind_research(self, research_id):
        if not research_id or self.research_id not in (None, research_id):
            raise ValueError("Super run research identity cannot change")
        return replace(
            self, research_id=research_id, execution=self.execution._advance()
        )

    def lock_definition(self, proposal, *, proposal_sha256, definition_sha256):
        if self.execution.status != "prepared" or self.proposal_sha256:
            raise ValueError("Super definition may be locked only once after preflight")
        settings = proposal["settings"]
        if (
            settings["region"] != self.region
            or settings["delay"] not in self.allowed_delays
        ):
            raise ValueError("Super definition changes the admitted scope")
        if (
            self.requested_delay is not None
            and settings["delay"] != self.requested_delay
        ):
            raise ValueError("Super definition changes the requested Delay")
        if not all(proposal.get(key) for key in ("selection", "combo")):
            raise ValueError("Super definition requires native selection and combo")
        return replace(
            self,
            proposal_sha256=proposal_sha256,
            candidate_definition_sha256=definition_sha256,
            execution=self.execution._advance(),
        )

    def with_execution(self, execution):
        if execution.created_at != self.execution.created_at:
            raise ValueError("Super execution identity cannot change")
        return replace(self, execution=execution)

    def record_evaluation(self, qualification):
        if qualification.workflow != "super":
            raise ValueError("Super qualification belongs to another workflow")
        return self.with_execution(
            self.execution.evaluate(qualification, qualification.policy_sha256)
        )

    def scope_evidence(self):
        return {
            "schema_version": 1,
            "run_id": self.run_id,
            "workflow": "super",
            "research_id": self.research_id,
            "region": self.region,
            "objective": self.objective,
            "requested_delay": self.requested_delay,
            "allowed_delays": list(self.allowed_delays),
            "platform_super_schema": json.loads(self.schema_json),
            "active_submitted_pool": json.loads(self.pool_json),
            "observed_at": self.observed_at,
        }
