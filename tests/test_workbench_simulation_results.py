"""Use actual local Intent and Receipt evidence; no gateway or provider."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock
import unittest

from alpha_research.application.queries.simulation_results import simulation_page
from alpha_research.simulation.repository import IntentRepository
from alpha_research.state.store import atomic_write_json


class SimulationResultsTests(unittest.TestCase):
    def test_readback_pending_tampering_and_diagnostic_exclusion(self):
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            tasks = Mock()
            tasks.list.return_value = []
            repository = IntentRepository(root)
            def create(name, workflow):
                path = root / "runs" / name / "simulation_intent.json"
                path.parent.mkdir(parents=True)
                repository.create(path, workflow=workflow, run_id=name, batch_id=name,
                                  request={"variants": [{"expression": "rank(close)"}]},
                                  settings={"region": "USA", "delay": 1, "universe": "TOP3000"})
                return path
            path = create("complete", "regular")
            create("pending", "super")
            create("diagnostic", "diagnostic")
            response = path.with_name("response.json")
            receipt = path.with_name("receipt.json")
            row = {"alpha_id": "A1", "success": True, "details": {"id": "A1", "is": {"sharpe": 1.2}}}
            result = {"results": [row]}
            atomic_write_json(response, result)
            atomic_write_json(receipt, row)
            digest = hashlib.sha256(json.dumps(result, ensure_ascii=False, sort_keys=True,
                                               default=str, allow_nan=False).encode()).hexdigest()
            repository.transition(path, expected_status="PREPARED", status="POSTING")
            repository.transition(path, expected_status="POSTING", status="RESPONSE_RECEIVED",
                                  response_ref=str(response), response_sha256=digest)
            repository.transition(path, expected_status="RESPONSE_RECEIVED", status="READ_BACK",
                                  receipt_ref=str(receipt), alpha_ids=["A1"])
            report = simulation_page(root, tasks)
            self.assertEqual(report["total"], 2)
            verified = simulation_page(root, tasks, verified_only=True)
            self.assertEqual(verified["total"], 1)
            self.assertEqual(verified["items"][0]["metrics"]["sharpe"], 1.2)
            self.assertEqual(simulation_page(root, tasks, ids=[verified["items"][0]["id"]])["total"], 1)
            atomic_write_json(receipt, {"alpha_id": "tampered"})
            report = simulation_page(root, tasks)
            self.assertFalse(report["scan_complete"])
            self.assertIn("READBACK_UNVERIFIED", {row["evidence_status"] for row in report["items"]})
            self.assertEqual(simulation_page(root, tasks, verified_only=True)["total"], 0)

    def test_readback_cardinality_is_frozen_by_request_not_receipt(self):
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            tasks = Mock()
            tasks.list.return_value = []
            repository = IntentRepository(root)
            def settle(name, workflow, request, ids):
                path = root / "runs" / name / "simulation_intent.json"
                path.parent.mkdir(parents=True)
                repository.create(path, workflow=workflow, run_id=name, batch_id=name,
                                  request=request, settings={"region": "USA", "delay": 1})
                rows = [{"alpha_id": alpha, "details": {"id": alpha}} for alpha in ids]
                response, receipt = path.with_name("response.json"), path.with_name("receipt.json")
                result = {"results": rows}
                atomic_write_json(response, result)
                atomic_write_json(receipt, rows[0] if len(rows) == 1 else rows)
                digest = hashlib.sha256(json.dumps(result, ensure_ascii=False, sort_keys=True,
                                                   default=str, allow_nan=False).encode()).hexdigest()
                repository.transition(path, expected_status="PREPARED", status="POSTING")
                repository.transition(path, expected_status="POSTING", status="RESPONSE_RECEIVED",
                                      response_ref=str(response), response_sha256=digest)
                repository.transition(path, expected_status="RESPONSE_RECEIVED", status="READ_BACK",
                                      receipt_ref=str(receipt), alpha_ids=ids)
            variants = {"variants": [{"expression": "rank(close)"}, {"expression": "rank(volume)"}]}
            settle("complete", "regular", variants, ["A", "B"])
            settle("partial", "regular", variants, ["C"])
            settle("native-extra", "super", {"selection": "x", "combo": "y"}, ["D", "E"])
            settle("same-source", "optimization",
                   {"origin_alpha_id": "SOURCE", "variants": [{"expression": "rank(close)"}]}, ["SOURCE"])
            report = simulation_page(root, tasks)
            self.assertFalse(report["scan_complete"])
            self.assertEqual(report["unreadable_count"], 3)
            verified = simulation_page(root, tasks, verified_only=True)
            self.assertEqual({row["alpha_id"] for row in verified["items"]}, {"A", "B"})
            self.assertEqual(report["total"], 5)


if __name__ == "__main__":
    unittest.main()
