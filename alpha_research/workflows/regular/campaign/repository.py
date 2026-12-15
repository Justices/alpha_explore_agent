"""Campaign files and their derived records share one durable owner."""

import re
from datetime import datetime, timezone, timedelta
from pathlib import Path
from alpha_research.state.store import atomic_write_json
from alpha_research.state.trusted_evidence import read_trusted_json
from alpha_research.state.writer_lock import SingleWriterLock
from alpha_research.workflows.regular.campaign.deletion import CampaignDeletionPlan
from alpha_research.progress import write_progress
from alpha_research.workflows.regular.campaign.contracts import _key, completed_item_indexes
from alpha_research.workflows.regular.campaign.coverage import CampaignCoverageProjection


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
        try:
            state = read_trusted_json(path, label="Campaign state")
        except (OSError, ValueError, RuntimeError):
            state = {}
        if (
            not isinstance(state, dict)
            or state.get("campaign_id") != campaign_id
            or state.get("deleted_at")
        ):
            raise ValueError("Campaign 不存在或已删除")
        return path, state

    def deletion_plan(self, campaign_id):
        path, state = self.load(campaign_id)
        return CampaignDeletionPlan(self.root, self.records, path, state)

    def delete(self, campaign_id, *, deletion_root=None, deletion_key=None):
        """Remove owned local evidence while the caller holds its writer lock."""
        with SingleWriterLock(self.root / "state/logs/model_log.lock"):
            self.deletion_plan(campaign_id).execute(root=deletion_root, key=deletion_key)

    def publish_record(self, kind, record):
        """Upsert a versioned record without timestamp regressions."""
        store = self.records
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
            saved = read_trusted_json(path, label="Campaign state")
            if (not isinstance(saved, dict)
                    or saved.get("campaign_id") != state["campaign_id"]
                    or saved.get("deleted_at")
                    or saved.get("updated_at") != state.get("updated_at")):
                raise ValueError("Campaign checkpoint changed; reload before saving")
        summaries = CampaignCoverageProjection(state).summarize()
        completed = completed_item_indexes(state)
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
                    "continuous": state.get("continuous", False),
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
