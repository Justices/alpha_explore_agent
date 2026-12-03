"""Read research and task evidence without launching or advancing anything."""

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

from alpha_research.application.queries.research.service import build_status_report
from alpha_research.orchestration.tasks.capacity import effective_capacity
from alpha_research.orchestration.tasks.launch_evidence import recent_progress
from alpha_research.qualification.pool import CandidatePool, policy_hash
from alpha_research.state.records import ResearchRecordStore
from alpha_research.state.store import StopSignals
from alpha_research.state.task_workspace import task_identity, task_stop_flag
from alpha_research.workflows.regular.campaign import campaign_can_resume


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

    def events(self, task_id):
        row = self.tasks.load(task_id)
        return recent_progress(self.tasks.logs(task_id) / (row["launch_id"] + ".jsonl"))

    def capacity(self):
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
        rows = self.tasks.list()
        capacity = self.capacity()
        allocation, pending = capacity["scheduler"], capacity["platform"]
        for row in rows:
            task_id = row["task_id"]
            row["reserved_slots"] = allocation["allocations"].get(task_id, 0)
            if row["status"] in {"queued", "running", "recovering"}:
                row["scheduler_state"] = (
                    "admitted" if row["reserved_slots"] else "waiting"
                )
            row["queue_position"] = (
                queue["waiting"].index(task_id) + 1
                if task_id in queue["waiting"]
                else None
            )
            row["pending_simulations"] = pending["by_task"].get(task_id, 0)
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
