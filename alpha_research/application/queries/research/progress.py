"""Read-only progress projections for batches, Cases and research Campaigns."""

import re

from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.trusted_evidence import read_trusted_json

from alpha_research.workflows.regular.campaign import campaign_can_resume
from alpha_research.workflows.regular.campaign.preflight import preflight
from alpha_research.domain.research_contract import current_research_contract
from alpha_research.workflows.regular.campaign.contracts import completed_item_indexes
from alpha_research.workflows.regular.batch_catalog import BatchCatalog
from alpha_research.workflows.regular.case_repository import CaseRepository


class ResearchProgressQuery:
    def __init__(self, root, campaign_can_resume_fn=campaign_can_resume):
        self.root = root
        self.campaign_can_resume = campaign_can_resume_fn

    def collect(self):
        root = self.root
        unfinished = [
            str(path) for path in BatchCatalog(runs_root=root / "runs").unfinished()
        ]
        cases = CaseRepository(root / "state").summaries()
        return unfinished, cases, self.campaigns()

    def campaign_paths(self):
        """Enumerate checkpoint names without reading plans, usage or simulation evidence."""
        root = self.root / "state" / "research_v1_1" / "campaign_runs"
        return sorted(path for path in root.glob("*.json")
                      if re.fullmatch(r"[0-9a-f]{32}\.json", path.name))

    def campaigns(self):
        """Reuse the canonical campaign projection without scanning unrelated cases."""
        campaigns = []
        for path in self.campaign_paths():
            try:
                if path.is_symlink() or not path.is_file():
                    raise ValueError("unsafe campaign state path")
                saved = read_trusted_json(path, label="Campaign state")
                if (
                    not isinstance(saved, dict)
                    or saved.get("campaign_id") != path.stem
                ):
                    raise ValueError("invalid campaign identity")
                if saved.get("deleted_at"):
                    continue
                request = saved.get("request")
                plan = saved.get("plan")
                items = saved.get("items")
                completed = saved.get("completed", [])
                active_index = saved.get("active_item")
                if not isinstance(completed, list):
                    raise ValueError("invalid completed batches")
                completed_indexes = completed_item_indexes(saved)
                dataset_ids = request.get("dataset_ids", []) if isinstance(request, dict) else []
                scope = (
                    {
                        key: request.get(key)
                        for key in (
                            "region", "category", "delay", "universe",
                            "objective", "max_batches", "ppa_profile",
                        )
                    }
                    if isinstance(request, dict)
                    else None
                )
                if isinstance(scope, dict):
                    scope["dataset_ids_count"] = len(dataset_ids) if isinstance(dataset_ids, list) else None
                active_scope = (
                    items[active_index]
                    if isinstance(items, list)
                    and type(active_index) is int
                    and 0 <= active_index < len(items)
                    else None
                )
                active_scopes = [active_scope] if active_scope is not None else []
                for entry in saved.get("running_batches", []):
                    index = entry.get("item_index")
                    if type(index) is not int or not isinstance(items, list) or not 0 <= index < len(items):
                        raise ValueError("invalid running Campaign scope")
                    active_scopes.append(items[index])
                coverage = (
                    {
                        "eligible_combinations": len(items),
                        "completed_combinations": len(completed_indexes),
                        "unexamined_combinations": len(items)
                        - len(completed_indexes),
                    }
                    if isinstance(items, list)
                    else None
                )
                compatible = current_research_contract(saved)
                campaigns.append(
                    {
                        "contract_compatible": compatible,
                        "campaign_id": saved.get("campaign_id"),
                        "campaign_revision": fingerprint_json(saved),
                        "model_preflight": preflight(self.root, saved) if compatible else None,
                        "dataset_blocks": {
                            name: reason for name, reason in saved.get("dataset_blocks", {}).items()
                            if name not in saved.get("pending_model_datasets", [])
                        },
                        "status": saved.get("status"),
                        "continuous": saved.get("continuous", False),
                        "batches_completed": len(saved.get("completed", [])),
                        "batches_attempted": saved.get("budget", {})
                        .get("used", {})
                        .get("batches"),
                        "simulation_slots": saved.get("simulation_slots"),
                        "request": scope,
                        "budget": saved.get("budget"),
                        "coverage": coverage,
                        "unresolved_count": len(plan.get("unresolved", []))
                        if isinstance(plan, dict) and isinstance(plan.get("unresolved", []), list)
                        else None,
                        "unselected_dataset_count": len(plan.get("unselected_dataset_ids", []))
                        if isinstance(plan, dict) and isinstance(plan.get("unselected_dataset_ids", []), list)
                        else None,
                        "plan_evidence_ref": saved.get("plan_evidence_ref"),
                        "error": saved.get("error"),
                        "subtasks_count": len(saved.get("subtasks", []))
                        if isinstance(saved.get("subtasks", []), list) else None,
                        "active_item": active_index,
                        "active_scope": active_scope,
                        "active_scopes": active_scopes,
                        "resumable": compatible and self.campaign_can_resume(saved),
                        "can_enable_continuation": (
                            compatible and isinstance(request, dict) and request.get("max_batches") is None
                            and saved.get("continuous") is not True
                            and saved.get("status") in {"scope_complete", "partial", "user_stopped", "unresolved"}
                        ),
                        "has_summary": path.with_name(
                            f"{path.stem}_summary.json"
                        ).is_file(),
                        "path": str(path),
                    }
                )
            except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError):
                campaigns.append(
                    {
                        "campaign_id": path.stem,
                        "path": str(path),
                        "status": "unreadable",
                    }
                )
        return campaigns
