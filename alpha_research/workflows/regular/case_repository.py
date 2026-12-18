"""Persist Case read models without owning Campaign scheduling or batch state."""

import json
import re
from threading import RLock
from pathlib import Path

from alpha_research.domain.time import advanced_time
from alpha_research.state.json_contract import read_strict_object
from alpha_research.state.store import atomic_write_json
from alpha_research.state.writer_lock import SingleWriterLock
from alpha_research.workflows.regular.case_state import CaseReadModel


class CaseRepository:
    def __init__(self, state_root):
        # This is the current on-disk Case summary location. Its old name is a
        # storage mapping, not a second Campaign API or scheduling authority.
        self.root = Path(state_root).resolve() / "campaigns"
        self._writes = RLock()

    def path_for(self, case_id):
        if (
            not isinstance(case_id, str)
            or re.fullmatch(r"[0-9a-f]{16}", case_id) is None
        ):
            raise ValueError("case ID must be its 16-character scope key")
        path = self.root / f"{case_id}.json"
        if any(item.is_symlink() for item in (path, *path.parents)):
            raise ValueError("case read model path is symlinked")
        return path

    def get(self, case_id):
        path = self.path_for(case_id)
        if not path.exists():
            return None
        record = read_strict_object(path, "case read model")
        if record.get("schema_version") != 1 or record.get("campaign_id") != case_id:
            raise ValueError("case read model schema or identity changed")
        return CaseReadModel(
            case_id=case_id,
            objective=record["objective"],
            scope_json=json.dumps(record["scope"], ensure_ascii=False, sort_keys=True),
            created_at=record["created_at"],
            updated_at=record["updated_at"],
            ledger_ref=record["candidate_ledger_ref"],
            research_id=record.get("research_id"),
            current_dataset=record.get("current_dataset"),
            current_batch=record.get("current_batch"),
            dataset_state=record.get("dataset_state"),
            selection_mode=record.get("selection_mode"),
            locked=record["locked"],
            auth_mode=record["auth_mode"],
            status=record["status"],
        )

    def summaries(self):
        rows = []
        for path in sorted(self.root.glob("*.json")):
            try:
                rows.append(self.get(path.stem).summary())
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                rows.append(
                    {"case_id": path.stem, "path": str(path), "status": "unreadable"}
                )
        return rows

    def begin_selection(
        self,
        case_id,
        *,
        objective,
        scope,
        research_id,
        dataset_id,
        ledger_ref,
        auth_mode,
    ):
        path = self.path_for(case_id)
        with self._writes, SingleWriterLock(path.with_suffix(".lock")):
            model = self.get(case_id)
            fixed_scope = {key: scope[key] for key in ("region", "universe", "delay")}
            if model is None:
                now = advanced_time()
                model = CaseReadModel(
                    case_id,
                    objective,
                    json.dumps(fixed_scope, ensure_ascii=False, sort_keys=True),
                    now,
                    now,
                    str(ledger_ref),
                )
            if (
                model.objective != objective
                or model.scope != fixed_scope
                or model.ledger_ref != str(ledger_ref)
            ):
                raise ValueError(
                    "case objective, scope or ledger identity cannot change"
                )
            model = model.begin_selection(
                research_id=research_id, dataset_id=dataset_id, auth_mode=auth_mode
            )
            self._save(model)
            return model

    def select_dataset(self, case_id, dataset_id, selection_mode):
        return self._transition(
            case_id, lambda case: case.select_dataset(dataset_id, selection_mode)
        )

    def activate_batch(self, case_id, batch_ref, *, dataset_id=None, selection_mode=None):
        def activate(case):
            # The Case summary has one current pointer. Bind both halves in
            # one write even if another Dataset selected this scope meanwhile.
            if dataset_id is not None:
                case = case.select_dataset(dataset_id, selection_mode)
            return case.activate_batch(batch_ref)
        return self._transition(case_id, activate)

    def complete_batch(self, case_id, batch_ref):
        return self._transition(case_id, lambda case: case.complete_batch(batch_ref))

    def record_completed(
        self, case_id, *, prereg, research_id, batch_ref, ledger_ref, auth_mode
    ):
        """Rebuild a missing read model from an already verified batch if needed."""
        path = self.path_for(case_id)
        with self._writes, SingleWriterLock(path.with_suffix(".lock")):
            model = self.get(case_id)
            scope = {
                key: prereg["scope"][key] for key in ("region", "universe", "delay")
            }
            if model is None:
                now = advanced_time()
                model = CaseReadModel(
                    case_id,
                    prereg["objective"],
                    json.dumps(scope, ensure_ascii=False, sort_keys=True),
                    now,
                    now,
                    str(ledger_ref),
                    research_id=research_id,
                    current_dataset=prereg["dataset_id"],
                    current_batch=str(batch_ref),
                    selection_mode=prereg["dataset_selection"]["mode"],
                    locked=prereg["dataset_selection"]["mode"] == "fixed",
                    auth_mode=auth_mode,
                )
            if (
                model.objective != prereg["objective"]
                or model.scope != scope
                or model.ledger_ref != str(ledger_ref)
            ):
                raise ValueError("completed batch differs from its Case identity")
            if model.research_id not in (
                None,
                research_id,
            ) or model.current_batch != str(batch_ref):
                return model
            completed = model.complete_batch(batch_ref)
            if completed != model:
                self._save(completed)
            return completed

    def void_batch(self, case_id, batch_ref):
        return self._transition(case_id, lambda case: case.void_batch(batch_ref))

    def finish(self, case_id, status):
        return self._transition(case_id, lambda case: case.finish(status))

    def _transition(self, case_id, transition):
        path = self.path_for(case_id)
        with self._writes, SingleWriterLock(path.with_suffix(".lock")):
            original = self.get(case_id)
            if original is None:
                raise ValueError("case must be selected before recording its outcome")
            changed = transition(original)
            if changed != original:
                self._save(changed)
            return changed

    def _save(self, case):
        atomic_write_json(
            self.path_for(case.case_id),
            {
                "schema_version": 1,
                "campaign_id": case.case_id,
                "research_id": case.research_id,
                "objective": case.objective,
                "scope": case.scope,
                "created_at": case.created_at,
                "updated_at": case.updated_at,
                "candidate_ledger_ref": case.ledger_ref,
                "current_dataset": case.current_dataset,
                "current_batch": case.current_batch,
                "dataset_state": case.dataset_state,
                "selection_mode": case.selection_mode,
                "locked": case.locked,
                "auth_mode": case.auth_mode,
                "status": case.status,
            },
        )
