"""Campaign files and their derived records share one durable owner."""

import hashlib
import json
import re
import shutil
from tempfile import mkdtemp
from datetime import datetime, timezone, timedelta
from pathlib import Path
from alpha_research.state.store import atomic_write_json, read_json
from alpha_research.progress import write_progress
from alpha_research.workflows.regular.campaign.contracts import _key, _subtask_summary


class CampaignRepository:
    def __init__(self, state_root, records):
        self.root = Path(state_root).resolve()
        self.records = records

    def load(self, campaign_id):
        if not isinstance(campaign_id, str) or not re.fullmatch(
            r"[0-9a-f]{32}", campaign_id
        ):
            raise ValueError("Campaign ID 无效")
        path = self.root / "state/research_v1_1/campaign_runs" / f"{campaign_id}.json"
        state = read_json(path, default={})
        if (
            not isinstance(state, dict)
            or state.get("campaign_id") != campaign_id
            or state.get("deleted_at")
        ):
            raise ValueError("Campaign 不存在或已删除")
        return path, state

    def delete(self, campaign_id):
        """Remove the files owned by this Campaign while the caller holds the writer lock."""
        root = self.root
        path, state = self.load(campaign_id)
        store = self.records
        research_id = f"regular:campaign:{campaign_id}"
        owned = {
            path,
            path.with_name(f"{campaign_id}_scope_plan.json"),
            path.with_name(f"{campaign_id}_summary.json"),
            root / "state" / "research_v1_1" / "iterations" / f"{campaign_id}.json",
            path.parent / "field_pools" / campaign_id,
            path.parent / "dataset_reviews" / campaign_id,
            root
            / "state/codex_threads"
            / hashlib.sha256(research_id.encode()).hexdigest(),
            store.path_for("campaign", campaign_id),
        }
        for item in state.get("items", []):
            subtask_id = _key(
                {"campaign_id": campaign_id, "dataset_id": item["dataset_id"]}
            )
            combination_id = _key(
                {
                    "subtask_id": subtask_id,
                    **{key: item[key] for key in ("region", "delay", "universe")},
                }
            )
            owned.update(
                (
                    store.path_for("dataset_subtask", subtask_id),
                    store.path_for("combination", combination_id),
                )
            )
        batches = []
        for context_path in (root / "runs").glob("*/*/*/*/*/batch_context.json"):
            context = read_json(context_path, default={})
            if (
                not isinstance(context, dict)
                or context.get("research_id") != research_id
            ):
                continue
            batch = context_path.parent
            batches.append(batch)
            owned.add(batch)
            for intent_path in batch.rglob("*_intent.json"):
                intent = read_json(intent_path, default={})
                if not isinstance(intent, dict) or intent.get("status") not in {
                    "READ_BACK",
                    "PREPARED",
                    "STOPPED_BEFORE_SUBMISSION",
                }:
                    raise ValueError(f"回测提交状态待确认，请先恢复 {batch.name}")
            case_key, run_id = (
                context.get("platform_case_key"),
                context.get("platform_run_id"),
            )
            if all(
                isinstance(key, str) and re.fullmatch(r"[A-Za-z0-9_-]+", key)
                for key in (case_key, run_id)
            ):
                session = root / "state/platform/cases" / case_key / "sessions" / run_id
                for marker_path in (session / "batches").glob("*.post_started.json"):
                    marker = read_json(marker_path, default={})
                    progress = read_json(
                        marker_path.with_suffix("").with_suffix(".progress.json"),
                        default={},
                    )
                    if (
                        not isinstance(marker, dict)
                        or not isinstance(progress, dict)
                        or progress.get("status") != "COMPLETE"
                        or not marker.get("request_sha256")
                        or progress.get("request_sha256") != marker["request_sha256"]
                    ):
                        raise ValueError(f"BRAIN 回执待确认，请先恢复 {batch.name}")
                owned.add(session)
        for kind in ("candidate", "preferred"):
            for record_path in (store.root / kind).glob("*.json"):
                body = record_path.read_text(encoding="utf-8").casefold()
                if any(
                    json.dumps(str(batch), ensure_ascii=False)[1:-1].casefold() in body
                    for batch in batches
                ):
                    raise ValueError("此 Campaign 的文件仍被候选或优选记录引用")
        for ref in (root / "state/logs/workbench").glob("*.campaign.json"):
            if read_json(ref) == {"campaign_id": campaign_id}:
                # Process receipts and leases belong to TaskSupervisor and
                # remain available after domain evidence is deleted.
                owned.add(ref)
        for ref in (root / "state/logs/model_calls").glob("*.record.json"):
            record = read_json(ref, default={})
            if isinstance(record, dict) and record.get("research_id") == research_id:
                call_id = ref.name.removesuffix(".record.json")
                owned.update(
                    ref.with_name(f"{call_id}.{kind}.json")
                    for kind in ("record", "context", "response")
                )
                session_id = record.get("session_id")
                if isinstance(session_id, str) and re.fullmatch(
                    r"[0-9a-f]{32}", session_id
                ):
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

    def publish_record(self, kind, record):
        store = self.records
        """Upsert a versioned record without timestamp regressions."""
        identity = {
            "campaign": "campaign_id",
            "dataset_subtask": "subtask_id",
            "combination": "combination_id",
        }[kind]
        try:
            previous = store.get(kind, record[identity])
        except FileNotFoundError:
            previous = None
        if (
            previous is not None
            and {
                key: value
                for key, value in previous.items()
                if key not in {"created_at", "updated_at"}
            }
            == record
        ):
            return
        now = datetime.now(timezone.utc)
        if previous is not None:
            last = datetime.fromisoformat(previous["updated_at"])
            if now <= last:
                now = last + timedelta(microseconds=1)
            record["created_at"] = previous["created_at"]
        else:
            record["created_at"] = now.isoformat()
        record["updated_at"] = now.isoformat()
        return store.put(
            kind,
            record,
            expected_updated_at=previous["updated_at"] if previous else None,
        )

    def save(self, state, path):
        """Commit the Campaign before updating its derived records."""
        path = Path(path).resolve()
        expected = (
            self.root
            / "state"
            / "research_v1_1"
            / "campaign_runs"
            / f"{state['campaign_id']}.json"
        )
        if path != expected or not re.fullmatch(r"[0-9a-f]{32}", state["campaign_id"]):
            raise ValueError("Campaign checkpoint path differs from its identity")
        if path.exists():
            saved = read_json(path)
            if not isinstance(saved, dict) or saved.get("updated_at") != state.get(
                "updated_at"
            ):
                raise ValueError("Campaign checkpoint changed; reload before saving")
        summaries = _subtask_summary(state)
        completed = {entry["item_index"] for entry in state["completed"]}
        subtask_ids = []
        records = []
        for summary in summaries:
            subtask_id = _key(
                {
                    "campaign_id": state["campaign_id"],
                    "dataset_id": summary["dataset_id"],
                }
            )
            subtask_ids.append(subtask_id)
            summary["subtask_id"] = subtask_id
            combination_ids = []
            for index, item in enumerate(state["items"]):
                if item["dataset_id"] != summary["dataset_id"]:
                    continue
                combination_id = _key(
                    {
                        "subtask_id": subtask_id,
                        "region": item["region"],
                        "delay": item["delay"],
                        "universe": item["universe"],
                    }
                )
                combination_ids.append(combination_id)
                combination = summary["combinations"][len(combination_ids) - 1]
                combination["combination_id"] = combination_id
                support_ref = state["plan_evidence_ref"]
                effective = {
                    "dataset_id": item["dataset_id"],
                    "region": item["region"],
                    "delay": item["delay"],
                    "universe": item["universe"],
                    "category": item["category"],
                }
                receipts = [
                    entry
                    for entry in state["completed"]
                    if entry["item_index"] == index
                ]
                records.append(
                    (
                        "combination",
                        {
                            "schema_version": 1,
                            "combination_id": combination_id,
                            "subtask_id": subtask_id,
                            "effective_settings": effective,
                            "support_evidence_ref": support_ref,
                            "status": combination["status"],
                            "failure_history": combination["failure_history"],
                            "batch_refs": [entry["batch_dir"] for entry in receipts],
                            "candidate_statuses": [
                                entry["candidate_status"] for entry in receipts
                            ],
                            "completed_batches": len(receipts),
                        },
                    )
                )
            summary["combination_ids"] = combination_ids
            records.append(
                (
                    "dataset_subtask",
                    {
                        "schema_version": 1,
                        "subtask_id": subtask_id,
                        "campaign_id": state["campaign_id"],
                        "dataset_id": summary["dataset_id"],
                        "combination_ids": combination_ids,
                        "combinations": summary["combinations"],
                        "completed_batches": summary["completed_batches"],
                        "status": summary["status"],
                    },
                )
            )
        state["subtasks"] = summaries
        request = state["request"]
        records.append(
            (
                "campaign",
                {
                    "schema_version": 2,
                    "campaign_id": state["campaign_id"],
                    "workflow": "regular",
                    "request": {
                        "objective": request["objective"],
                        "region": request["region"],
                        "dataset_ids": request["dataset_ids"],
                        "category": request["category"],
                        "delay": request["delay"],
                        "universe": request["universe"],
                        "profile": "ppa" if request["ppa_profile"] else "regular",
                    },
                    "scope_revision": 1,
                    "budget": state["budget"],
                    "dataset_subtask_ids": subtask_ids,
                    "plan_evidence_ref": state["plan_evidence_ref"],
                    "status": state["status"],
                    "stop_reason": state.get("error")
                    or (
                        state["status"]
                        if state["status"]
                        in (
                            "budget_complete",
                            "scope_complete",
                            "partial",
                            "user_stopped",
                            "unresolved",
                        )
                        else None
                    ),
                    "coverage": {
                        "eligible_combinations": len(state["items"]),
                        "completed_combinations": len(completed),
                        "unexamined_combinations": len(state["items"]) - len(completed),
                        "unselected_dataset_ids": state["plan"].get(
                            "unselected_dataset_ids", []
                        ),
                        "unresolved": state["plan"].get("unresolved", []),
                    },
                },
            )
        )
        now = datetime.now(timezone.utc)
        previous = state.get("updated_at")
        if isinstance(previous, str):
            last = datetime.fromisoformat(previous)
            if now <= last:
                now = last + timedelta(microseconds=1)
        state["updated_at"] = now.isoformat()
        atomic_write_json(path, state)
        failed_records = 0
        for kind, record in records:
            try:
                self.publish_record(kind, record)
            except (OSError, ValueError):
                failed_records += 1
        if failed_records:
            write_progress(f"Campaign 已保存，{failed_records} 条派生记录待同步")
