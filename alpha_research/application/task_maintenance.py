"""Explicit domain deletion guarded by the task's process and workspace leases."""

import hashlib
import json

from alpha_research.state.records import ResearchRecordStore
from alpha_research.state.launch_lifecycle import exit_acknowledged
from alpha_research.state.deletion import LocalDeletionTransaction
from alpha_research.state.store import atomic_write_json, read_json
from alpha_research.state.operation_lock import SubmissionGate
from alpha_research.state.writer_lock import SingleWriterLock
from alpha_research.state.workspaces import SharedWorkspaceLease, WorkspaceRegistry
from alpha_research.workflows.regular.campaign.repository import CampaignRepository


def local_deletion_allowed(row):
    """Use observed local execution, independent of the research outcome."""
    return (row.get("status") not in {"running", "recovering"}
            and not row.get("old_process_may_be_running")
            and not row.get("reserved_slots"))


def _campaign_cleanup_allowed(row, workspace):
    """Legacy campaign-only cleanup still requires an exit or acknowledgement."""
    return row.get("status") in {"exited", "cancelled"} or exit_acknowledged(row, workspace)


class TaskMaintenance:
    def __init__(self, tasks):
        self.tasks = tasks

    @staticmethod
    def deletion_key(task_id, campaign_id):
        return f"research:{task_id or 'unassigned'}:{campaign_id}"

    @staticmethod
    def task_deletion_key(task_id, launch_id, revision):
        return f"task:{task_id}:{launch_id}:{revision}"

    def _task_paths(self, binding):
        task_id = binding.task_id
        operation = self.tasks.root / "state/research_operations" / (task_id + ".json")
        return {binding.directory, operation, operation.with_suffix(".lock"), self.tasks.stop_path(task_id)}

    def delete_task(self, observed, *, requires_retention):
        """Remove a managed task while its supervisor and account are fenced."""
        task_id, launch_id = observed["task_id"], observed["launch_id"]
        if not local_deletion_allowed(observed):
            raise ValueError("任务正在运行，请等待退出后删除")
        binding = self.tasks.binding(task_id)
        manifest, _, lease = self.tasks.launch_paths(task_id, launch_id)
        key = self.task_deletion_key(task_id, launch_id, observed["revision"])
        with SingleWriterLock(lease), SingleWriterLock(binding.execution_lock):
            current = self.tasks.load(task_id)
            if current["revision"] != observed["revision"] or current["launch_id"] != launch_id:
                raise ValueError("任务状态已变化，请刷新后重试")
            # A child delayed before acquiring its lease must never start after cleanup.
            saved = read_json(manifest)
            if isinstance(saved, dict) and saved.get("status") in {"starting", "running"}:
                if saved.get("task_id") != task_id or saved.get("launch_id") != launch_id:
                    raise ValueError("启动记录与当前任务不匹配")
                atomic_write_json(manifest, {**saved, "status": "superseded"})

        # Windows requires the internal lock handles to be closed before moving the directory.
        with SubmissionGate(self.tasks.root / "state"):
            if self.tasks.load(task_id)["revision"] != observed["revision"] or self.tasks.binding(task_id) != binding:
                raise ValueError("任务状态已变化，请刷新后重试")
            paths = self._task_paths(binding)
            replacements = {}
            if requires_retention(binding):
                # Remove the executable record. Preserve the original evidence paths
                # so account occupancy and duplicate-POST detection still work.
                paths = {binding.directory / "task.json", self.tasks.stop_path(task_id)}
                identity = {"schema_version": 1, "task_id": task_id, "launch_id": launch_id,
                            "revision": current["revision"]}
                replacements[binding.directory / "task.deleted.json"] = json.dumps(identity).encode()
            LocalDeletionTransaction(self.tasks.root, paths, key=key, replacements=replacements).execute()

    def delete_campaign(self, task_id, campaign_id):
        row = self.tasks.load(task_id)
        binding = self.tasks.binding(task_id)
        workspace = binding.root
        if not _campaign_cleanup_allowed(row, workspace):
            raise ValueError("研究尚未确认退出")
        if not binding.owns(
            workspace / "state/research_v1_1/campaign_runs" / (campaign_id + ".json")
        ):
            raise ValueError("Campaign belongs to another research")
        _, _, lease = self.tasks.launch_paths(task_id, row["launch_id"])
        repository = CampaignRepository(workspace, ResearchRecordStore(workspace))
        whole_task = False
        with (
            SingleWriterLock(lease),
            SingleWriterLock(self.tasks.execution_lock(task_id)),
        ):
            current = self.tasks.load(task_id)
            if current["revision"] != row["revision"] or not _campaign_cleanup_allowed(current, workspace):
                raise ValueError("研究状态已变化，请刷新后重试")
            whole_task = binding.layout == "isolated" and repository.deletion_plan(campaign_id).exclusive_workspace()
            if not whole_task and binding.layout == "isolated":
                with SubmissionGate(self.tasks.root / "state"):
                    repository.delete(campaign_id, deletion_root=self.tasks.root,
                                      deletion_key=self.deletion_key(task_id, campaign_id))
        if whole_task:
            # The caller holds the supervisor/maintenance boundary. Close
            # internal lock handles before moving their directory on Windows.
            with SubmissionGate(self.tasks.root / "state"):
                if self.tasks.load(task_id)["revision"] != row["revision"]:
                    raise ValueError("研究状态已变化，请刷新后重试")
                LocalDeletionTransaction(self.tasks.root, self._task_paths(binding),
                                         key=self.deletion_key(task_id, campaign_id)).execute()
        elif binding.layout == "shared":
            # Its lease handle has closed; this lock lives outside task metadata.
            with (SharedWorkspaceLease(workspace), SubmissionGate(self.tasks.root / "state"),
                  SingleWriterLock(workspace / "state/logs/model_log.lock")):
                if self.tasks.load(task_id)["revision"] != row["revision"]:
                    raise ValueError("研究状态已变化，请刷新后重试")
                plan = repository.deletion_plan(campaign_id)
                budget = workspace / "state/simulation_budgets" / (hashlib.sha256(task_id.encode()).hexdigest() + ".json")
                plan.paths.update(self._task_paths(binding))
                plan.paths.update({budget, budget.with_suffix(".lock")})
                plan.paths.update(workspace / ref for ref in binding.references)
                plan.execute(root=self.tasks.root, key=self.deletion_key(task_id, campaign_id))
        return {"deleted": campaign_id, "task_id": task_id}

    def delete_unassigned_campaign(self, campaign_id):
        """Delete existing root evidence only while it has no managed owner."""
        root = self.tasks.root
        repository = CampaignRepository(root, ResearchRecordStore(root))
        path, _ = repository.load(campaign_id)
        if WorkspaceRegistry(root).owner(path) is not None:
            raise ValueError("研究已绑定到任务，需通过该任务操作")
        with SharedWorkspaceLease(root):
            with SubmissionGate(root / "state"):
                repository.delete(campaign_id, deletion_key=self.deletion_key(None, campaign_id))
        return {"deleted": campaign_id, "task_id": None}
