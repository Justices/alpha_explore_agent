"""Regression contracts for stop signal."""


from alpha_research.domain.task_execution import TaskStorageError
from tests.campaign_case import CampaignCase


class StopSignalSymlinkTests(CampaignCase):
    def test_dangling_global_stop_blocks_operations(self):
        self.stopped()
        self.assertEqual(self.occupied(),2)

    def test_launch_stop_dangling_symlink_also_blocks(self):
        stopped=self.stopped()
        with self.assertRaises(TaskStorageError):
            self.writer.drain(self.task,self.lease)
        self.assertEqual(self.reader.inspect(self.task["task_id"])["session_stop_at"],stopped["session_stop_at"])

    def test_cli_stop_reports_symlink_violation_without_traceback(self):
        with self.assertRaises(TaskStorageError) as e:
            self.writer.stop(dict(self.register(),task_id="../unowned"),reason="stop")
        self.assertNotIn("Traceback",str(e.exception))

    def test_resume_cannot_clear_a_symlinked_stop_flag(self):
        self.stopped()
        with self.assertRaises(TaskStorageError):
            self.writer.requeue(self.task,command="resume")

    def test_stop_flag_set_does_not_follow_symlink(self):
        a,b=self.register(),self.register()
        with self.assertRaises(TaskStorageError):
            self.writer.stop(dict(a,launch_id=b["launch_id"]),reason="stop")
        self.assertEqual(self.reader.inspect(b["task_id"])["status"],"queued")
