"""Regular batch lifecycle; transport occupancy remains owned by SimulationIntent."""

from dataclasses import dataclass, replace
import re

from alpha_research.domain.time import advanced_time
from alpha_research.workflows.regular.batch_context import BatchContext
from alpha_research.workflows.regular.errors import ResearchError


@dataclass(frozen=True)
class RegularBatch:
    context: BatchContext
    revision: int = 0
    updated_at: str | None = None
    phase: str = "inputs_captured"
    probe_plan_sha256: str | None = None
    field_plan_sha256: str | None = None
    prereg_sha256: str | None = None
    readback_sha256: str | None = None
    results_sha256: str | None = None
    result_status: str | None = None
    attribution_status: str | None = None
    void_reason: str | None = None

    def __post_init__(self):
        if (
            not isinstance(self.context, BatchContext)
            or type(self.revision) is not int
            or self.revision < 0
        ):
            raise ResearchError("invalid Regular batch identity or revision")
        if self.phase not in {
            "inputs_captured",
            "diagnostics_planned",
            "fields_planned",
            "preregistered",
            "read_back",
            "evaluated",
            "attributed",
            "retired",
        }:
            raise ResearchError("invalid Regular batch phase")
        digests = (
            self.probe_plan_sha256,
            self.field_plan_sha256,
            self.prereg_sha256,
            self.readback_sha256,
            self.results_sha256,
        )
        if any(
            value is not None
            and (
                not isinstance(value, str)
                or re.fullmatch(r"[0-9a-f]{64}", value) is None
            )
            for value in digests
        ):
            raise ResearchError("invalid Regular batch evidence fingerprint")
        if self.readback_sha256 and not self.prereg_sha256:
            raise ResearchError("batch readback is missing its preregistration")
        if (
            self.results_sha256
            and not self.context.field_research
            and not self.readback_sha256
        ):
            raise ResearchError("batch results are missing their readback")
        if self.phase == "inputs_captured" and any(digests):
            raise ResearchError("an input-only batch cannot carry execution evidence")
        if self.phase == "attributed" and (
            not self.results_sha256 or self.attribution_status != "complete"
        ):
            raise ResearchError("attributed batch is missing its completed result")

    def _advance(self, **changes):
        if all(getattr(self, key) == value for key, value in changes.items()):
            return self
        if self.phase == "retired":
            raise ResearchError("retired batch cannot advance")
        return replace(
            self,
            **changes,
            revision=self.revision + 1,
            updated_at=advanced_time(self.updated_at),
        )

    def _lock(self, name, digest, phase):
        if not isinstance(digest, str) or len(digest) != 64:
            raise ResearchError("batch artifact fingerprint is invalid")
        previous = getattr(self, name)
        if previous is not None:
            if previous != digest:
                raise ResearchError("locked batch evidence changed")
            return self
        return self._advance(**{name: digest, "phase": phase})

    def plan_diagnostics(self, digest):
        if self.prereg_sha256 or self.field_plan_sha256:
            if self.probe_plan_sha256 != digest:
                raise ResearchError(
                    "diagnostic plan cannot change after production planning"
                )
            return self
        return self._lock("probe_plan_sha256", digest, "diagnostics_planned")

    def plan_fields(self, digest):
        if not self.context.field_research or self.prereg_sha256:
            raise ResearchError("field plans belong to a parent field batch")
        return self._lock("field_plan_sha256", digest, "fields_planned")

    def preregister(self, digest):
        if self.context.field_research:
            raise ResearchError("field parent cannot submit a production simulation")
        return self._lock("prereg_sha256", digest, "preregistered")

    def read_back(self, digest):
        if self.prereg_sha256 is None:
            raise ResearchError("readback requires the original preregistration")
        return self._lock("readback_sha256", digest, "read_back")

    def evaluate(self, digest, *, result_status, attribution_status):
        if not self.context.field_research and self.readback_sha256 is None:
            raise ResearchError("batch evaluation requires verified readback")
        if attribution_status not in {"pending", "unresolved", "complete"}:
            raise ResearchError("invalid batch attribution outcome")
        return self._advance(
            results_sha256=digest,
            result_status=result_status,
            attribution_status=attribution_status,
            phase="attributed" if attribution_status == "complete" else "evaluated",
        )

    def retire(self, reason):
        if self.readback_sha256 or self.results_sha256:
            raise ResearchError(
                "batch execution evidence must be reconciled before retirement"
            )
        return self._advance(phase="retired", void_reason=reason)
