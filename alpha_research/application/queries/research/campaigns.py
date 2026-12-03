"""Read-only status projections for unfinished batches and research campaigns."""
import json
import re

from alpha_research.workflows.regular.campaign import campaign_can_resume


def collect_campaign_state(root, campaign_can_resume_fn=campaign_can_resume):
    runs = root / "runs"
    unfinished = []
    if runs.exists():
        for context in runs.rglob("batch_context.json"):
            batch_dir = context.parent
            if (batch_dir / "void.json").exists():
                continue
            intent_path = batch_dir / "simulation_intent.json"
            results_path = batch_dir / "results.json"
            try:
                closed = (results_path.exists() and intent_path.exists() and
                          json.loads(intent_path.read_text(encoding="utf-8")).get(
                              "status") == "READ_BACK")
            except (OSError, ValueError):
                closed = False
            if not closed:
                unfinished.append(str(batch_dir))
                continue
            prereg_path = batch_dir / "prereg.json"
            if prereg_path.exists():
                try:
                    prereg = json.loads(prereg_path.read_text(encoding="utf-8"))
                    if prereg.get("remedy_reference"):
                        diagnosis = json.loads((batch_dir / "diagnosis.json").read_text(
                            encoding="utf-8"))
                        if (diagnosis.get("remedy_outcome") or {}).get("status") != "recorded":
                            unfinished.append(str(batch_dir))
                except (OSError, ValueError):
                    unfinished.append(str(batch_dir))
        for batch_dir in runs.glob("*/*/*/*/*"):
            if (batch_dir.is_dir() and
                    re.fullmatch(r"\d{8}_\d{6}_[0-9a-f]{8}", batch_dir.name) and
                    not (batch_dir / "batch_context.json").exists() and
                    not (batch_dir / "void.json").exists() and
                    str(batch_dir) not in unfinished):
                unfinished.append(str(batch_dir))
    campaign_root = root / "state" / "campaigns"
    campaigns = []
    if campaign_root.exists():
        for path in sorted(campaign_root.glob("*.json")):
            try:
                campaigns.append(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                campaigns.append({"path": str(path), "status": "unreadable"})
    v11_campaigns = []
    v11_root = root / "state" / "research_v1_1" / "campaign_runs"
    if v11_root.exists():
        for path in sorted(v11_root.glob("*.json")):
            if not re.fullmatch(r"[0-9a-f]{32}\.json", path.name):
                continue
            try:
                if path.is_symlink() or not path.is_file():
                    raise ValueError("unsafe campaign state path")
                saved = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(saved, dict) or saved.get("campaign_id") != path.stem:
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
                completed_indexes = {entry["item_index"] for entry in completed
                    if isinstance(entry, dict) and type(entry.get("item_index")) is int
                    and isinstance(items, list) and 0 <= entry["item_index"] < len(items)}
                scope = ({key: request.get(key) for key in (
                    "region", "dataset_ids", "category", "delay", "universe",
                    "objective", "max_batches", "ppa_profile")}
                    if isinstance(request, dict) else None)
                active_scope = (items[active_index] if isinstance(items, list)
                    and type(active_index) is int and 0 <= active_index < len(items)
                    else None)
                coverage = ({
                    "eligible_combinations": len(items),
                    "completed_combinations": len(completed_indexes),
                    "unexamined_combinations": len(items) - len(completed_indexes),
                } if isinstance(items, list) else None)
                v11_campaigns.append({
                    "campaign_id": saved.get("campaign_id"),
                    "status": saved.get("status"),
                    "batches_completed": len(saved.get("completed", [])),
                    "batches_attempted": saved.get("budget", {}).get("used", {}).get("batches"),
                    "simulation_slots": saved.get("simulation_slots"),
                    "request": scope,
                    "budget": saved.get("budget"),
                    "coverage": coverage,
                    "unresolved": plan.get("unresolved") if isinstance(plan, dict) else None,
                    "unselected_dataset_ids": plan.get("unselected_dataset_ids") if isinstance(plan, dict) else None,
                    "plan_evidence_ref": saved.get("plan_evidence_ref"),
                    "error": saved.get("error"),
                    "subtasks": saved.get("subtasks", []),
                    "active_item": active_index,
                    "active_scope": active_scope,
                    "resumable": campaign_can_resume_fn(saved),
                    "has_summary": path.with_name(f"{path.stem}_summary.json").is_file(),
                    "path": str(path)})
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                v11_campaigns.append({"campaign_id": path.stem, "path": str(path), "status": "unreadable"})
    return unfinished, campaigns, v11_campaigns
