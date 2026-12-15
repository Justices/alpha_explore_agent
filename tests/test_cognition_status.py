"""Cognition status projection must not replace legacy research queries."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch
import unittest

from alpha_research.application.queries.service import QueryService
from alpha_research.application.cognition_evidence import evidence_path
from alpha_research.state.sealed import write_sealed_json
from alpha_research.state.fingerprint import fingerprint_json


class CognitionStatusTests(unittest.TestCase):
    def test_only_explicit_cognition_workflow_uses_new_projection(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            task = "a" * 32
            row = {"task_id": task}
            tasks = SimpleNamespace(root=root, load=lambda _: row,
                                     binding=lambda _: SimpleNamespace(task_id=task, root=root, layout="isolated",
                                                                       configuration=root / "config"))
            queries = QueryService(root=root, tasks=tasks)
            with patch.object(queries, "research", return_value={"status": "ok"}) as research:
                self.assertEqual(queries.task(task)["status"], "ok")
                row["workflow"] = "data_cognition"
                result = queries.task(task)
                self.assertEqual(result["catalog_status"], "NOT_FOUND")
                self.assertEqual(result["result_status"], "NOT_FOUND")
                research.assert_called_once()

    def test_result_identity_and_schema(self):
        from alpha_research.application.queries.cognition import cognition_status
        with TemporaryDirectory() as directory:
            row = {"task_id": "a" * 32, "workflow": "data_cognition", "args": ["cognition-data"]}
            path = evidence_path(directory).with_name("result.json")
            result = {"schema_version": 1, "task_id": row["task_id"],
                      "command_sha256": fingerprint_json(row["args"]), "result": {"status": "PUBLISHED"}}
            write_sealed_json(path, result)
            self.assertEqual(cognition_status(row, directory)["result"]["status"], "PUBLISHED")
            write_sealed_json(path, {**result, "schema_version": 2})
            with self.assertRaises(ValueError):
                cognition_status(row, directory)
