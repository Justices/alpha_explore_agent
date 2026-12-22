"""Task deletion must be explicit, current, local to its owner and safe under failure."""

from contextlib import closing
from unittest.mock import patch

from alpha_research.domain.task_execution import TaskStorageError, current_revision
from alpha_research.state.postgresql import workbench
from tests.database_case import DatabaseCase
from workbench.application.database import DatabaseWorkbench


class TaskDeletionTests(DatabaseCase):
    def setUp(self):
        super().setUp()
        self.env["ALPHA_RESEARCH_DB_CLEANUP_DSN"] = self.dsn + " user=task_cleanup"
        self.app = self.enterContext(closing(DatabaseWorkbench(self.env)))

    @staticmethod
    def removal(row):
        snapshot = current_revision(row)
        snapshot.pop("session_revision")
        return dict(snapshot, confirm=True)

    def visible(self):
        return {row["task_id"] for row in self.app.report({"area": "tasks"})["rows"]}

    def test_missing_confirmation_or_incomplete_identity_leaves_queue_unchanged(self):
        queued = self.register()
        request = self.removal(queued)
        invalid = [{k: v for k, v in request.items() if k != field} for field in request]
        invalid.extend(
            [dict(request, confirm=False), dict(request, confirm=1), dict(request, path="other")]
        )
        for payload in invalid:
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                self.app.remove(payload)
        self.assertEqual(self.visible(), {queued["task_id"]})
        self.assertEqual(self.reader.inspect(queued["task_id"])["revision"], queued["revision"])

    def test_rename_invalidates_old_confirmation_without_affecting_neighbours(self):
        first, other = self.register(), self.register()
        original = self.removal(first)
        changed = self.writer.rename(first, "保留研究")
        for stale in (original, dict(self.removal(changed), launch_id=other["launch_id"])):
            with self.subTest(stale=stale), self.assertRaises(TaskStorageError):
                self.app.remove(stale)
        self.assertEqual(self.visible(), {first["task_id"], other["task_id"]})
        self.assertEqual(self.app.remove(self.removal(changed))["cleanup"], "completed")
        self.assertEqual(self.visible(), {other["task_id"]})
        self.assertEqual(self.reader.inspect(other["task_id"])["revision"], other["revision"])

    def test_dispatch_after_confirmation_blocks_removal_and_preserves_slots(self):
        queued = self.register()
        current, _ = self.start(queued)
        before = self.occupied()
        self.assertGreater(before, 0)
        for row in (queued, current):
            with self.subTest(status=row["status"]), self.assertRaises(TaskStorageError):
                self.app.remove(self.removal(row))
        self.assertEqual(self.occupied(), before)
        self.assertEqual(self.visible(), {current["task_id"]})

    def test_failed_delete_does_not_start_cleanup(self):
        task = self.register()
        with (
            patch.object(workbench, "delete_task", side_effect=TaskStorageError("DATABASE_UNAVAILABLE")),
            patch.object(workbench, "cleanup") as cleanup,
        ):
            with self.assertRaises(TaskStorageError):
                self.app.remove(self.removal(task))
            cleanup.assert_not_called()
        self.assertEqual(self.visible(), {task["task_id"]})

    def test_cleanup_failure_does_not_revive_deleted_task_or_claim_completion(self):
        queued = self.register()
        with patch.object(workbench, "cleanup", side_effect=TaskStorageError("DATABASE_UNAVAILABLE")):
            result = self.app.remove(self.removal(queued))
        self.assertTrue(result["deleted"])
        self.assertNotEqual(result.get("cleanup"), "completed")
        self.assertFalse(self.visible())
