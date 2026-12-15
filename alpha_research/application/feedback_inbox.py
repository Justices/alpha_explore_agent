"""Bounded live discovery of account-owned feedback batches, not a new index."""
from pathlib import Path
import re
from alpha_research.knowledge.intelligence_contracts import digest_value


class FeedbackInbox:
    def __init__(self, tasks, regular, native):
        self.tasks, self.regular, self.native = tasks, regular, native

    @staticmethod
    def sources(owner, workflow):
        root = owner.root
        if workflow == "regular":
            candidates = [p.parent for p in (root / "runs").glob("*/*/*/*/*/execution/*/intelligence_feedback")]
            candidates.extend((root / "state/research_v1_1/optimization").glob("*_simulation_intent.json"))
        else:
            directory = "super_runs" if workflow == "super" else "optimization"
            candidates = (root / "state" / "research_v1_1" / directory).glob("*_simulation_intent.json")
        return sorted(p.relative_to(root).as_posix() for p in candidates
                      if owner.owns(p) and not any(x.is_symlink() for x in (p, *p.parents)))

    def list(self, *, cursor=None, limit=10):
        if type(limit) is not int or not 1 <= limit <= 20:
            raise ValueError("invalid feedback inbox page size")
        after_task, after_batch, after_proposal = "", "", None
        if cursor is not None:
            if not isinstance(cursor, dict) or set(cursor) != {"task_id", "batch_ref", "proposal_cursor"}:
                raise ValueError("invalid feedback inbox cursor")
            after_task, after_batch, after_proposal = (cursor[k] for k in ("task_id", "batch_ref", "proposal_cursor"))
            if (not isinstance(after_task, str) or not re.fullmatch(r"[0-9a-f]{32}", after_task)
                    or not isinstance(after_batch, str) or Path(after_batch).is_absolute()
                    or ".." in Path(after_batch).parts or len(after_batch) > 1024):
                raise ValueError("invalid feedback inbox cursor")
            if after_proposal is not None:
                digest_value(after_proposal)
        rows = sorted((row for row in self.tasks.list() if row.get("workflow") in {"regular", "super", "optimization"}
                       and not row.get("deleted_at") and row["task_id"] >= after_task),
                      key=lambda row: row["task_id"])
        items, tasks_scanned, sources_scanned, unavailable = [], 0, 0, 0
        last = None
        for row in rows:
            if tasks_scanned >= 20:
                return self._page(items, last, tasks_scanned, sources_scanned, unavailable)
            tasks_scanned += 1
            task_id, workflow = row["task_id"], row["workflow"]
            try:
                owner = self.tasks.binding(task_id)
                sources = self.sources(owner, workflow) if owner.layout == "isolated" else []
            except (OSError, ValueError, RuntimeError, KeyError, TypeError):
                unavailable += 1
                sources = []
            for batch_ref in sources:
                if task_id == after_task and (batch_ref < after_batch or
                        batch_ref == after_batch and after_proposal is None):
                    continue
                if sources_scanned >= 30:
                    return self._page(items, last, tasks_scanned, sources_scanned, unavailable)
                sources_scanned += 1
                last = {"task_id": task_id, "batch_ref": batch_ref, "proposal_cursor": None}
                native = batch_ref.endswith("_simulation_intent.json")
                service = self.native if native else self.regular
                previous = after_proposal if task_id == after_task and batch_ref == after_batch else None
                try:
                    result = service.inspect(task_id=task_id, batch_ref=batch_ref, after=previous, limit=limit)
                except (OSError, ValueError, RuntimeError, KeyError, TypeError):
                    # Do not expose data or path for a foreign or unverified source.
                    unavailable += 1
                    continue
                pending = {"PENDING_REVIEW", "NEEDS_EVIDENCE", "REVIEW_PREPARED", "RETRY_REQUIRED", "CONFLICT"}
                actionable = [item for item in result["items"] if item["publication"]["status"] in pending]
                retries = {phase: receipt for phase, receipt in result["retry"].items()
                           if receipt["status"] == "RETRY_REQUIRED"}
                if actionable or retries:
                    items.append({"task_id": task_id, "workflow": "optimization" if native and workflow == "regular" else workflow,
                                  "task_workflow": workflow, "batch_ref": batch_ref,
                                  "items": actionable, "retry": retries})
                if result["next_cursor"] is not None:
                    last["proposal_cursor"] = result["next_cursor"]
                    return self._page(items, last, tasks_scanned, sources_scanned, unavailable)
                if len(items) >= limit:
                    return self._page(items, last, tasks_scanned, sources_scanned, unavailable)
            last = {"task_id": task_id, "batch_ref": "\uffff", "proposal_cursor": None}
        return self._page(items, None, tasks_scanned, sources_scanned, unavailable)

    @staticmethod
    def _page(items, cursor, tasks_scanned, sources_scanned, unavailable):
        return {"items": items, "next_cursor": cursor, "tasks_scanned": tasks_scanned,
                "sources_scanned": sources_scanned, "unavailable_sources": unavailable,
                "consistency": "live_scan"}
