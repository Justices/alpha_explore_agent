"""Read research and task evidence without launching or advancing anything."""

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

from alpha_research.application.queries.research.service import build_status_report
from alpha_research.orchestration.tasks.capacity import effective_capacity
from alpha_research.application.queries.progress import recent_progress
from alpha_research.orchestration.tasks.launch_repository import LaunchRepository
from alpha_research.integrations.process.observation import ProcessObserver
from alpha_research.qualification.pool import CandidatePool, policy_hash
from alpha_research.state.records import ResearchRecordStore
from alpha_research.state.store import StopSignals
from alpha_research.state.task_workspace import task_identity, task_stop_flag
from alpha_research.workflows.regular.campaign import campaign_can_resume
from alpha_research.workflows.regular.campaign.repository import CampaignRepository


class QueryService:
    def __init__(self, *, root, tasks=None, runtime=None):
        self.root = Path(root).resolve()
        self.tasks = tasks
        self.runtime = runtime

    def research(self, root=None, config=None):
        root = Path(root) if root is not None else self.root
        stop = StopSignals(root / "state")
        identity = task_identity(root)
        if identity:
            shared, task_id = identity
            stop.global_flag = shared / "state" / "stop.flag"
            stop.launch_flag = task_stop_flag(shared, task_id)
        return build_status_report(
            SimpleNamespace(config=config),
            root,
            stop,
            candidate_pool_type=CandidatePool,
            record_store_type=ResearchRecordStore,
            policy_hash_fn=policy_hash,
            campaign_can_resume_fn=campaign_can_resume,
        )

    def task(self, task_id):
        self.tasks.load(task_id)
        return self.research(self.tasks.workspace(task_id))

    def owner_for(self, target, task_id):
        if not isinstance(target, str) or not target.strip() or "\x00" in target:
            raise ValueError("研究目标无效")
        matches = []
        for row in [self.tasks.load(task_id)]:
            values = {row["task_id"], row["launch_id"]}
            values.update(
                value
                for key, value in (row.get("outcome") or {}).items()
                if key
                in {"campaign_id", "run_id", "simulation_intent_ref", "record_ref"}
                and isinstance(value, str)
            )
            workspace = self.tasks.workspace(row["task_id"])
            owns_path = Path(target).is_absolute() and Path(
                target
            ).resolve().is_relative_to(workspace)
            owns_campaign = (
                len(target) == 32
                and all(c in "0123456789abcdef" for c in target)
                and (
                    workspace
                    / "state"
                    / "research_v1_1"
                    / "campaign_runs"
                    / (target + ".json")
                ).is_file()
            )
            if target in values or owns_path or owns_campaign:
                matches.append(row)
        if len(matches) != 1:
            raise ValueError("研究记录未唯一绑定到受管任务")
        return matches[0]

    def observed_task(self, row, active=()):
        if row["task_id"] not in active and row["status"] in {
            "running",
            "recovering",
            "execution_unknown",
        }:
            return {
                **row,
                **ProcessObserver().inspect(
                    self.tasks.workspace(row["task_id"]),
                    row["launch_id"],
                    workflow=row["active_workflow"],
                ),
            }
        return row

    def launches(self, *, active=()):
        rows = []
        for task in self.tasks.list():
            for launch in LaunchRepository(self.tasks.logs(task["task_id"])).history():
                current = launch["launch_id"] == task["launch_id"]
                projection = (
                    self.observed_task(task, active)
                    if current
                    else LaunchRepository(self.tasks.logs(task["task_id"])).observe(
                        launch
                    )
                )
                rows.append(
                    {
                        **launch,
                        **(projection.get("outcome") or {}),
                        **projection,
                        "task_id": task["task_id"],
                        "events": self.events(task["task_id"]) if current else [],
                    }
                )
        return sorted(
            rows,
            key=lambda row: (
                row.get("updated_at", row.get("started_at", "")),
                row["launch_id"],
            ),
            reverse=True,
        )[:50]

    def campaign_summary(self, campaign_id, task_id):
        task = self.owner_for(campaign_id, task_id)
        workspace = self.tasks.workspace(task["task_id"])
        path, _ = CampaignRepository(workspace, ResearchRecordStore(workspace)).load(
            campaign_id
        )
        return json.loads(
            path.with_name(f"{campaign_id}_summary.json").read_text(encoding="utf-8")
        )

    def workspace_report(self, config=None):
        report = self.research(config=config)
        if self.tasks is None:
            return report
        for task in self.tasks.list():
            snapshot = self.task(task["task_id"])
            for key, values in snapshot.items():
                if isinstance(values, list):
                    report[key].extend(
                        {**item, "task_id": task["task_id"]}
                        if isinstance(item, dict)
                        else item
                        for item in values
                    )
            pool = snapshot["global_alpha_pool"]
            if pool["status"] != "available":
                report["global_alpha_pool"]["status"] = "unavailable"
            report["global_alpha_pool"].setdefault("entries", []).extend(
                {**item, "task_id": task["task_id"]} for item in pool.get("entries", [])
            )
        pool = report["global_alpha_pool"]
        grouped = {}
        for item in pool.get("entries", []):
            grouped.setdefault(item["alpha_id"], []).append(item)
        pool["entries"] = [
            max(rows, key=lambda row: (row["latest_updated_at"], row["candidate_id"]))
            for rows in grouped.values()
        ]
        pool["alpha_count"] = len(pool["entries"])
        pool["candidate_count"] = sum(
            row["candidate_status"] == "CANDIDATE" for row in pool["entries"]
        )
        pool["preferred_count"] = sum(
            row["candidate_status"] == "CANDIDATE"
            and row["preferred_status"] == "PREFERRED"
            for row in pool["entries"]
        )
        report["v11_candidates"] = [
            row for row in pool["entries"] if row["candidate_status"] == "CANDIDATE"
        ]
        report["v11_preferred"] = [
            row
            for row in report["v11_candidates"]
            if row["preferred_status"] == "PREFERRED"
        ]
        return report

    def events(self, task_id):
        row = self.tasks.load(task_id)
        return recent_progress(self.tasks.logs(task_id) / (row["launch_id"] + ".jsonl"))

    def capacity(self):
        if self.runtime is None:
            return {
                "scheduler": {
                    "limit": 8,
                    "reserved": None,
                    "effective_available": None,
                    "allocations": {},
                    "status": "unavailable",
                },
                "platform": {"pending": None, "by_task": {}, "status": "unavailable"},
            }
        allocation = self.runtime.allocator.snapshot()
        platform = self.runtime.capacity_snapshot()
        return {
            "scheduler": {
                **allocation,
                "effective_available": effective_capacity(
                    allocation["allocations"], platform
                ),
            },
            "platform": platform,
        }

    def task_list(self, queue):
        rows = [
            self.observed_task(row, queue.get("active", ()))
            for row in self.tasks.list()
        ]
        capacity = self.capacity()
        allocation, pending = capacity["scheduler"], capacity["platform"]
        for row in rows:
            task_id = row["task_id"]
            row["reserved_slots"] = (
                allocation["allocations"].get(task_id, 0)
                if self.runtime is not None
                else None
            )
            if row["status"] in {"queued", "running", "recovering"}:
                row["scheduler_state"] = (
                    "admitted" if row["reserved_slots"] else "waiting"
                )
            row["queue_position"] = (
                queue["waiting"].index(task_id) + 1
                if task_id in queue["waiting"]
                else None
            )
            row["pending_simulations"] = (
                pending["by_task"].get(task_id, 0) if self.runtime is not None else None
            )
            row["expression_queue"] = self.expression_queue(task_id)
        return {
            "enabled": True,
            "observed_at": datetime.now(timezone.utc).isoformat(),
            "queue_paused": queue["paused"],
            **capacity,
            "items": sorted(rows, key=lambda row: row["created_at"], reverse=True),
        }

    def expression_queue(self, task_id):
        runs = self.tasks.workspace(task_id) / "runs"
        counts = {
            "published_groups": 0,
            "published_expressions": 0,
            "waiting": 0,
            "submitted": 0,
            "read_back": 0,
            "unresolved": 0,
        }
        for path in runs.rglob("field_research_plan.json"):
            if path.is_symlink():
                counts["unresolved"] += 1
                continue
            try:
                plan = json.loads(path.read_text(encoding="utf-8"))
                if plan.get("schema_version") != 2:
                    raise ValueError("unreadable field plan")
                for entry in plan["groups"]:
                    counts["published_groups"] += 1
                    counts["published_expressions"] += entry["size"]
                    batch = path.parent
                    suffix = hashlib.sha256(
                        f"{batch.name}:{entry['group']}".encode()
                    ).hexdigest()[:8]
                    child = batch / "execution" / f"{batch.name[:-8]}{suffix}"
                    intent = child / "simulation_intent.json"
                    if (child / "execution_failure.json").is_file():
                        counts["unresolved"] += 1
                    elif intent.is_file():
                        status = json.loads(intent.read_text(encoding="utf-8"))[
                            "status"
                        ]
                        bucket = {
                            "READ_BACK": "read_back",
                            "PREPARED": "waiting",
                            "POSTING": "submitted",
                            "RESPONSE_RECEIVED": "submitted",
                        }.get(status, "unresolved")
                        counts[bucket] += 1
                    else:
                        counts["waiting"] += 1
            except (OSError, ValueError, KeyError, TypeError):
                counts["unresolved"] += 1
        return counts
