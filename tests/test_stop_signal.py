"""Launch-bound stop and resume safeguards."""

from uuid import uuid4

from alpha_research.domain.task_execution import TaskStorageError
from tests.campaign_case import CampaignCase


class StopSignalSymlinkTests(CampaignCase):
    def test_stop_holds_active_reservation(self):
        self.stopped()
        self.assertEqual(self.occupied(), 2)

    def test_drain_rejects_stale_task_without_changing_stop_time(self):
        stopped = self.stopped()
        with self.assertRaises(TaskStorageError):
            self.writer.drain(self.task, self.lease)
        self.assertEqual(
            self.reader.inspect(self.task["task_id"])["session_stop_at"], stopped["session_stop_at"]
        )

    def test_invalid_stop_task_id_is_rejected_without_traceback(self):
        with self.assertRaises(TaskStorageError) as e:
            self.writer.stop(dict(self.register(), task_id="../unowned"), reason="stop")
        self.assertNotIn("Traceback", str(e.exception))

    def test_stopped_session_cannot_be_requeued_directly(self):
        self.stopped()
        with self.assertRaises(TaskStorageError):
            self.writer.requeue(self.task, action_id=uuid4().hex, command="resume")

    def test_swapped_launch_cannot_stop_another_task(self):
        a, b = self.register(), self.register()
        with self.assertRaises(TaskStorageError):
            self.writer.stop(dict(a, launch_id=b["launch_id"]), reason="stop")
        self.assertEqual(self.reader.inspect(b["task_id"])["status"], "queued")
