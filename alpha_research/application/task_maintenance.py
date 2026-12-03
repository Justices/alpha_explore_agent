"""Explicit domain deletion guarded by the task's process and workspace leases."""

from alpha_research.state.records import ResearchRecordStore
from alpha_research.state.writer_lock import SingleWriterLock
from alpha_research.state.workspaces import SharedWorkspaceLease, WorkspaceRegistry
from alpha_research.workflows.regular.campaign.repository import CampaignRepository


class TaskMaintenance:
    def __init__(self, tasks):
        self.tasks = tasks

    def delete_campaign(self, task_id, campaign_id):
        row = self.tasks.load(task_id)
        if row["status"] not in {"exited", "cancelled"}:
            raise ValueError("研究尚未确认退出")
        workspace = self.tasks.workspace(task_id)
        if not self.tasks.binding(task_id).owns(
            workspace / "state/research_v1_1/campaign_runs" / (campaign_id + ".json")
        ):
            raise ValueError("Campaign belongs to another research")
        _, _, lease = self.tasks.launch_paths(task_id, row["launch_id"])
        with (
            SingleWriterLock(lease),
            SingleWriterLock(self.tasks.execution_lock(task_id)),
        ):
            CampaignRepository(workspace, ResearchRecordStore(workspace)).delete(
                campaign_id
            )
        return {"deleted": campaign_id, "task_id": task_id}

    def delete_unassigned_campaign(self, campaign_id):
        """Delete existing root evidence only while it has no managed owner."""
        root = self.tasks.root
        repository = CampaignRepository(root, ResearchRecordStore(root))
        path, _ = repository.load(campaign_id)
        if WorkspaceRegistry(root).owner(path) is not None:
            raise ValueError("研究已绑定到任务，需通过该任务操作")
        with SharedWorkspaceLease(root):
            repository.delete(campaign_id)
        return {"deleted": campaign_id, "task_id": None}
