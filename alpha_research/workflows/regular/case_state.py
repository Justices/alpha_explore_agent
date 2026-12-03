"""Immutable read model for one objective and Region/Delay/Universe case."""

from dataclasses import dataclass, replace
import json

from alpha_research.domain.time import advanced_time


@dataclass(frozen=True)
class CaseReadModel:
    case_id: str
    objective: str
    scope_json: str
    created_at: str
    updated_at: str
    ledger_ref: str
    research_id: str | None = None
    current_dataset: str | None = None
    current_batch: str | None = None
    dataset_state: str | None = None
    selection_mode: str | None = None
    locked: bool = False
    auth_mode: str = "auto"
    status: str = "new"

    def __post_init__(self):
        if (
            not self.case_id
            or not self.objective
            or not self.ledger_ref
            or not isinstance(self.scope, dict)
            or type(self.locked) is not bool
        ):
            raise ValueError("case read model identity is invalid")

    def summary(self):
        return {
            "case_id": self.case_id,
            "research_id": self.research_id,
            "objective": self.objective,
            "scope": self.scope,
            "status": self.status,
            "current_dataset": self.current_dataset,
            "current_batch": self.current_batch,
            "dataset_state": self.dataset_state,
            "selection_mode": self.selection_mode,
            "locked": self.locked,
            "candidate_ledger_ref": self.ledger_ref,
            "auth_mode": self.auth_mode,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @property
    def scope(self):
        return json.loads(self.scope_json)

    def begin_selection(self, *, research_id, dataset_id, auth_mode):
        if not research_id:
            raise ValueError("case selection requires its research identity")
        return replace(
            self,
            research_id=research_id,
            current_dataset=dataset_id,
            current_batch=None,
            dataset_state="selecting",
            selection_mode="fixed" if dataset_id else "autonomous",
            locked=bool(dataset_id),
            auth_mode=auth_mode,
            status="active",
            updated_at=advanced_time(self.updated_at),
        )

    def select_dataset(self, dataset_id, selection_mode):
        if not dataset_id or selection_mode not in {"fixed", "autonomous"}:
            raise ValueError("case selection requires a verified Dataset and mode")
        return replace(
            self,
            current_dataset=dataset_id,
            dataset_state="selected",
            selection_mode=selection_mode,
            locked=selection_mode == "fixed",
            status="active",
            updated_at=advanced_time(self.updated_at),
        )

    def activate_batch(self, batch_ref):
        if not self.current_dataset or not batch_ref:
            raise ValueError("active batch requires a selected Dataset")
        return replace(
            self,
            current_batch=str(batch_ref),
            dataset_state="active",
            status="active",
            updated_at=advanced_time(self.updated_at),
        )

    def complete_batch(self, batch_ref):
        # A field-plan child cannot clear its parent or another active batch.
        if self.current_batch not in (None, str(batch_ref)):
            return self
        return replace(
            self,
            current_batch=None,
            dataset_state="evaluated",
            status="batch_complete",
            updated_at=advanced_time(self.updated_at),
        )

    def void_batch(self, batch_ref):
        if self.current_batch != str(batch_ref):
            return self
        return replace(
            self,
            current_batch=None,
            dataset_state="draft_voided",
            status="draft_voided",
            updated_at=advanced_time(self.updated_at),
        )

    def finish(self, status):
        if status not in {
            "target_reached",
            "model_paused",
            "user_stopped",
            "batch_limit_reached",
            "partial",
            "unresolved",
        }:
            raise ValueError("unsupported case outcome")
        return replace(
            self,
            status=status,
            dataset_state=status,
            current_batch=self.current_batch
            if status in {"partial", "unresolved"}
            else None,
            updated_at=advanced_time(self.updated_at),
        )
