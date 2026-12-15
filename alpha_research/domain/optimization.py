"""Domain Optimization source lineage, independent branches and run aggregation."""

import hashlib
import json
from dataclasses import dataclass, replace

from alpha_research.domain.native_execution import NativeExecution
from alpha_research.domain.time import advanced_time


@dataclass(frozen=True)
class SourceIdentity:
    source_id: str
    alpha_id: str
    source_type: str
    snapshot_ref: str
    snapshot_sha256: str
    properties_sha256: str

    def __post_init__(self):
        if self.source_type not in {"regular", "super"}:
            raise ValueError("optimization source family is unresolved")
        if not all(
            (
                self.source_id,
                self.alpha_id,
                self.snapshot_ref,
                self.snapshot_sha256,
                self.properties_sha256,
            )
        ):
            raise ValueError("optimization requires complete immutable source evidence")


@dataclass(frozen=True)
class CandidateBranch:
    branch_id: str
    run_id: str
    research_id: str
    source: SourceIdentity
    objective: str
    rationale: str
    changes_json: str
    settings_json: str
    execution: NativeExecution
    hypothesis: str | None = None
    dataset_id: str | None = None
    proposal_sha256: str | None = None
    candidate_definition_sha256: str | None = None
    report_ref: str | None = None
    source_unchanged_verified: bool = False
    revision: str | None = None
    evidence_origin: str | None = None

    def __post_init__(self):
        if not self.run_id or not self.research_id or not self.objective.strip():
            raise ValueError("branch requires its run, research identity and objective")
        if not self.rationale.strip() or not json.loads(self.changes_json):
            raise ValueError("branch requires a rationale and described changes")
        if self.execution.candidate_alpha_id == self.source.alpha_id:
            raise ValueError("optimization candidate must be independent of the source")

    @property
    def settings(self):
        return json.loads(self.settings_json)

    def with_execution(self, execution):
        if execution.created_at != self.execution.created_at:
            raise ValueError("branch execution identity cannot change")
        return replace(self, execution=execution)

    def verify_source(self, *, properties_sha256):
        if properties_sha256 != self.source.properties_sha256:
            raise ValueError("source Alpha definition changed")
        if not self.execution.readback_ref:
            raise ValueError("post-simulation source verification requires readback")
        return replace(
            self, source_unchanged_verified=True, execution=self.execution._advance()
        )

    def source_unresolved(self):
        return replace(
            self,
            source_unchanged_verified=False,
            execution=self.execution._advance(
                status="source_integrity_unresolved",
                unresolved=("source_alpha_definition_changed_or_unreadable",),
            ),
        )

    def attach_report(self, report_ref):
        if not self.source_unchanged_verified or not self.execution.audit_ref:
            raise ValueError(
                "optimization report requires readback, source check and audit"
            )
        return replace(
            self, report_ref=str(report_ref), execution=self.execution._advance()
        )

    def record_evaluation(self, qualification, policy_sha256):
        if qualification.workflow != "optimization":
            raise ValueError("branch qualification belongs to another workflow")
        if not self.report_ref or not self.source_unchanged_verified:
            raise ValueError("optimization qualification requires its completed report")
        return self.with_execution(
            self.execution.evaluate(qualification, policy_sha256)
        )


@dataclass(frozen=True)
class OptimizationRun:
    run_id: str
    research_id: str
    source: SourceIdentity
    objective: str
    settings_json: str
    dataset_id: str | None
    created_at: str
    updated_at: str
    status: str = "source_locked"
    branch_ids: tuple[str, ...] = ()
    branch_outcomes: tuple[tuple[str, str], ...] = ()
    revision: str | None = None
    evidence_origin: str | None = None

    def register_branch(self, branch):
        self._verify_branch(branch)
        if branch.branch_id in self.branch_ids:
            raise ValueError("branch is already registered")
        return replace(
            self,
            branch_ids=(*self.branch_ids, branch.branch_id),
            status="branches_planned",
            updated_at=advanced_time(self.updated_at),
        )

    def record_branch_outcome(self, branch):
        self._verify_branch(branch)
        if branch.branch_id not in self.branch_ids:
            raise ValueError("branch outcome requires prior registration")
        outcomes = dict(self.branch_outcomes)
        outcomes[branch.branch_id] = branch.execution.status
        complete = len(outcomes) == len(self.branch_ids) and all(
            value == "candidate_evaluated" for value in outcomes.values()
        )
        return replace(
            self,
            branch_outcomes=tuple(sorted(outcomes.items())),
            status="reviewed" if complete else "researching",
            updated_at=advanced_time(self.updated_at),
        )

    def stop_without_branch(self, reason):
        if self.branch_ids or reason not in {
            "user_stopped",
            "duplicate_proposal_blocked",
        }:
            raise ValueError("only an unbranched run can stop before submission")
        return replace(self, status=reason, updated_at=advanced_time(self.updated_at))

    def _verify_branch(self, branch):
        if (
            branch.run_id != self.run_id
            or branch.research_id != self.research_id
            or branch.source != self.source
            or branch.objective != self.objective
            or branch.settings_json != self.settings_json
        ):
            raise ValueError("branch changes its source run or locked scope")


def expression_code(value):
    """Extract expression text from a platform expression object or a string."""
    return value.get("code") if isinstance(value, dict) else value


def source_properties(details):
    """Return the immutable Alpha definition, excluding changing performance metrics."""
    family = str(details.get("type") or "").upper()
    settings = details.get("settings") if isinstance(details.get("settings"), dict) else {}

    if family == "REGULAR":
        definition = {"regular": expression_code(details.get("regular"))}
    else:
        block = details.get("super") if isinstance(details.get("super"), dict) else {}
        definition = {
            "selection": expression_code(details.get("selection") or block.get("selection")),
            "combo": expression_code(details.get("combo") or block.get("combo")),
        }
    return {"id": details.get("id"), "type": family, "settings": settings, **definition}


def source_properties_digest(details):
    """Stable digest used by Optimization source identity and repository checks."""
    raw = json.dumps(
        source_properties(details), ensure_ascii=False, sort_keys=True,
        separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()
