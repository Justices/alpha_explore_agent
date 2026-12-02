"""Campaign request identity, lifecycle contracts and work-item projections."""
import hashlib
import json
import re
import shutil
from tempfile import mkdtemp
from datetime import datetime, timezone, timedelta
from itertools import zip_longest
from pathlib import Path
from alpha_research.state.store import (
    atomic_write_json, has_only_completed_probes, is_pre_submission_draft, read_json,
)
from alpha_research.state.records import ResearchRecordStore

def _now():
    return datetime.now(timezone.utc).isoformat()


def _key(request):
    raw = json.dumps(request, sort_keys=True, ensure_ascii=False,
                     separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:32]


def load_saved_campaign(state_root, campaign_id):
    if not isinstance(campaign_id, str) or not re.fullmatch(r"[0-9a-f]{32}", campaign_id):
        raise ValueError("Campaign ID 无效")
    path = Path(state_root) / "state/research_v1_1/campaign_runs" / f"{campaign_id}.json"
    state = read_json(path, default={})
    if not isinstance(state, dict) or state.get("campaign_id") != campaign_id or state.get("deleted_at"):
        raise ValueError("Campaign 不存在或已删除")
    return path, state


def campaign_can_resume(state):
    budget = state.get("budget", {})
    reviews = state.get("dataset_reviews", {})
    return (state.get("active_item") is not None
            or budget.get("used", {}).get("batches", 0) < budget.get("limits", {}).get("batches", 0)
            or any(_needs_dataset_review(receipt, reviews) for receipt in state.get("completed", [])))


def _needs_dataset_review(receipt, reviews):
    return (bool(receipt.get("attribution_status") or receipt.get("reconciled"))
            and reviews.get(receipt["dataset_id"], {}).get("status")
            not in {"complete", "no_selection", "optimization_deferred"})


def delete_saved_campaign(state_root, campaign_id):
    """Remove the files owned by this Campaign while the caller holds the writer lock."""
    root = Path(state_root).resolve()
    path, state = load_saved_campaign(root, campaign_id)
    store = ResearchRecordStore(root)
    research_id = f"regular:campaign:{campaign_id}"
    owned = {
        path, path.with_name(f"{campaign_id}_scope_plan.json"),
        path.with_name(f"{campaign_id}_summary.json"),
        root / "state" / "research_v1_1" / "iterations" / f"{campaign_id}.json",
        path.parent / "field_pools" / campaign_id,
        path.parent / "dataset_reviews" / campaign_id,
        root / "state/codex_threads" / hashlib.sha256(research_id.encode()).hexdigest(),
        store.path_for("campaign", campaign_id),
    }
    for item in state.get("items", []):
        subtask_id = _key({"campaign_id": campaign_id, "dataset_id": item["dataset_id"]})
        combination_id = _key({"subtask_id": subtask_id, **{
            key: item[key] for key in ("region", "delay", "universe")}})
        owned.update((store.path_for("dataset_subtask", subtask_id),
                      store.path_for("combination", combination_id)))
    batches = []
    for context_path in (root / "runs").glob("*/*/*/*/*/batch_context.json"):
        context = read_json(context_path, default={})
        if not isinstance(context, dict) or context.get("research_id") != research_id:
            continue
        batch = context_path.parent
        batches.append(batch)
        owned.add(batch)
        for intent_path in batch.rglob("*_intent.json"):
            intent = read_json(intent_path, default={})
            if not isinstance(intent, dict) or intent.get("status") not in {
                    "READ_BACK", "PREPARED", "STOPPED_BEFORE_SUBMISSION"}:
                raise ValueError(f"回测提交状态待确认，请先恢复 {batch.name}")
        case_key, run_id = context.get("platform_case_key"), context.get("platform_run_id")
        if all(isinstance(key, str) and re.fullmatch(r"[A-Za-z0-9_-]+", key)
               for key in (case_key, run_id)):
            session = root / "state/platform/cases" / case_key / "sessions" / run_id
            for marker_path in (session / "batches").glob("*.post_started.json"):
                marker = read_json(marker_path, default={})
                progress = read_json(marker_path.with_suffix("").with_suffix(".progress.json"), default={})
                if (not isinstance(marker, dict) or not isinstance(progress, dict)
                        or progress.get("status") != "COMPLETE"
                        or not marker.get("request_sha256")
                        or progress.get("request_sha256") != marker["request_sha256"]):
                    raise ValueError(f"BRAIN 回执待确认，请先恢复 {batch.name}")
            owned.add(session)
    for kind in ("candidate", "preferred"):
        for record_path in (store.root / kind).glob("*.json"):
            body = record_path.read_text(encoding="utf-8").casefold()
            if any(json.dumps(str(batch), ensure_ascii=False)[1:-1].casefold() in body
                   for batch in batches):
                raise ValueError("此 Campaign 的文件仍被候选或优选记录引用")
    for ref in (root / "state/logs/workbench").glob("*.campaign.json"):
        if read_json(ref) == {"campaign_id": campaign_id}:
            launch_id = ref.name.removesuffix(".campaign.json")
            owned.update((ref, ref.with_name(launch_id + ".jsonl"),
                          ref.with_name(launch_id + ".launch.json"),
                          ref.with_name(launch_id + ".child.json"),
                          ref.with_name(launch_id + ".child.lock")))
    for ref in (root / "state/logs/model_calls").glob("*.record.json"):
        record = read_json(ref, default={})
        if isinstance(record, dict) and record.get("research_id") == research_id:
            call_id = ref.name.removesuffix(".record.json")
            owned.update(ref.with_name(f"{call_id}.{kind}.json")
                         for kind in ("record", "context", "response"))
            session_id = record.get("session_id")
            if isinstance(session_id, str) and re.fullmatch(r"[0-9a-f]{32}", session_id):
                owned.add(root / "state/logs/model_sessions" / f"{session_id}.json")
    for target in owned:
        if not target.is_relative_to(root) or target.resolve() != target:
            raise ValueError("研究文件路径超出所属目录")
    staging = Path(mkdtemp(prefix=".delete-campaign-", dir=root))
    moved = []
    try:
        for target in [*sorted(owned - {path}), path]:
            if target.exists():
                destination = staging / target.relative_to(root)
                destination.parent.mkdir(parents=True, exist_ok=True)
                target.rename(destination)
                moved.append((target, destination))
    except OSError:
        for target, destination in reversed(moved):
            destination.rename(target)
        shutil.rmtree(staging)
        raise
    shutil.rmtree(staging)


def _work_items(plan):
    by_dataset = [
        [{"dataset_id": dataset["dataset_id"], "category": dataset["category"],
          "region": combo["region"], "delay": combo["delay"], "universe": combo["universe"]}
         for combo in dataset["combinations"]]
        for dataset in plan["datasets"]]
    return [item for round_items in zip_longest(*by_dataset)
            for item in round_items if item is not None]


def _subtask_summary(state):
    groups = {}
    completed = {entry["item_index"] for entry in state["completed"]}
    fully_completed = {entry["item_index"] for entry in state["completed"]
                       if entry.get("field_research_status") != "partial"}
    failures = {}
    for failure in state.get("failures", []):
        failures.setdefault(failure["item_index"], []).append(failure)
    for index, item in enumerate(state["items"]):
        group = groups.setdefault(item["dataset_id"], {
            "dataset_id": item["dataset_id"], "combinations": [],
            "completed_batches": 0, "status": "eligible"})
        if index == state.get("active_item"):
            status = state["status"]
            group["status"] = status
        elif index in completed:
            status = "completed" if index in fully_completed else "partial"
            if status == "partial" and group["status"] == "eligible":
                group["status"] = "partial"
        elif index in failures:
            status = "unresolved"
            group["status"] = "unresolved"
        elif state["status"] in {"budget_complete", "scope_complete", "partial", "unresolved"}:
            status = "skipped_budget"
        else:
            status = "eligible"
        group["combinations"].append({
            "region": item["region"], "delay": item["delay"],
            "universe": item["universe"], "status": status,
            "failure_history": failures.get(index, [])})
    for entry in state["completed"]:
        groups[entry["dataset_id"]]["completed_batches"] += 1
    for group in groups.values():
        review = state.get("dataset_reviews", {}).get(group["dataset_id"])
        if review:
            group["dataset_review"] = review
        if group["status"] != "eligible":
            continue
        if all(item["status"] == "completed" for item in group["combinations"]):
            group["status"] = "covered"
        elif state["status"] in {"budget_complete", "scope_complete", "partial", "unresolved"}:
            group["status"] = "partial_budget"
    return [groups[key] for key in sorted(groups)]
