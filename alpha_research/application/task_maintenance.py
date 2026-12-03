"""Explicit domain deletion guarded by the task's process and workspace leases."""

from alpha_research.state.records import ResearchRecordStore
from alpha_research.state.writer_lock import SingleWriterLock
from alpha_research.workflows.regular.campaign.repository import CampaignRepository


class TaskMaintenance:
    def __init__(self, tasks):
        self.tasks = tasks

    def delete_campaign(self, task_id, campaign_id):
        row = self.tasks.load(task_id)
        if row["status"] not in {"exited", "cancelled"}:
            raise ValueError("研究尚未确认退出")
        workspace = self.tasks.workspace(task_id)
        _, _, lease = self.tasks.launch_paths(task_id, row["launch_id"])
        with (
            SingleWriterLock(lease),
            SingleWriterLock(workspace / "state" / "agent.lock"),
        ):
            CampaignRepository(workspace, ResearchRecordStore(workspace)).delete(
                campaign_id
            )
        return {"deleted": campaign_id, "task_id": task_id}
