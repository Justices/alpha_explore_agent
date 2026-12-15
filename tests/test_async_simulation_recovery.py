"""Original submission recovery must be asynchronous without creating another POST."""

import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from tests import test_independent_runtime as fixtures
from alpha_research.integrations.brain.common import PlatformError, PlatformNetworkError
from alpha_research.state.store import read_json, atomic_write_json, file_sha256
from alpha_research.integrations.brain.gateway import Gateway, GatewayError
from alpha_research.simulation.repository import IntentRepository
from alpha_research.simulation.coordinator import SimulationCoordinator
from alpha_research.simulation.budget import SimulationBudget


class AsyncSimulationRecoveryTests(unittest.TestCase):
    _set_case_pnl = fixtures.TestIndependentRuntime._set_case_pnl
    _admit = fixtures.TestIndependentRuntime._admit
    _request = fixtures.TestIndependentRuntime._request

    def setUp(self):
        fixtures.TestIndependentRuntime.setUp(self)
        self._admit()

    def posts(self):
        return sum(call[0] == "POST" for call in self.client.calls)

    def interrupt(self, *, unknown=False):
        if unknown:
            self.client.post_error = TimeoutError("lost response")
        else:
            self.client.poll_error = TimeoutError("interrupted reader")
        with self.assertRaises(PlatformError):
            self.runtime.services.submission.regular(self._request())
        self.client.post_error = None

    def resume(self, **params):
        return self.runtime.dispatch("enqueue_simulation_resume", {**self.runner, **params})

    def collect(self, handle):
        return self.runtime.dispatch("collect_simulation_job", {
            "job_ids": [handle["job_id"]], "wait_seconds": 2,
        })

    def test_original_reader_starts_with_no_free_platform_slots(self):
        self.interrupt()
        with patch.object(self.runtime.task.capacity, "snapshot", return_value={"available": 0}):
            handle = self.resume()
            result = self.collect(handle)
        self.assertEqual(result["status"], "COMPLETE")
        self.assertEqual(result["result"]["results"][0]["alpha_id"], "A1")
        self.assertEqual(self.posts(), 1)

    def test_missing_location_keeps_original_unknown_and_no_job(self):
        self.interrupt(unknown=True)
        root = self.runtime.services.workspace.run_root / "batches"
        before = {str(p): p.read_bytes() for p in root.iterdir() if p.is_file()}
        with self.assertRaises(PlatformNetworkError) as caught:
            self.resume()
        self.assertEqual(caught.exception.code, "SIMULATION_OUTCOME_UNKNOWN")
        self.assertEqual(self.posts(), 1)
        self.assertEqual(self.runtime.task.jobs.active_count, 0)
        self.assertEqual(before, {str(p): p.read_bytes() for p in root.iterdir() if p.is_file()})

    @patch("alpha_research.integrations.brain.runtime.transport.time.sleep")
    def test_proven_unsubmitted_has_separate_inspection_and_post_phases(self, sleep):
        from requests import ConnectTimeout
        self.client.post_error = ConnectTimeout()
        with self.assertRaises(PlatformError):
            self.runtime.services.submission.regular(self._request())
        self.client.post_error = None
        inspected = self.resume()
        self.assertEqual(inspected["status"], "UNSUBMITTED")
        self.assertEqual(self.posts(), 4)
        result = self.collect(self.resume(allow_submit=True))
        self.assertEqual(result["status"], "COMPLETE")
        self.assertEqual(self.posts(), 5)
        self.assertEqual(self.client.calls[-1][0], "GET")

    def test_duplicate_recovery_rejected_before_starting_another_reader(self):
        self.interrupt()
        collector = self.runtime.services.submission.collector
        with patch.object(collector, "finish", wraps=collector.finish) as finish:
            handle = self.resume()
            with self.assertRaises(PlatformError):
                self.resume()
            self.assertEqual(self.collect(handle)["status"], "COMPLETE")
            self.assertEqual(finish.call_count, 1)
        self.assertEqual(self.posts(), 1)

    def test_async_resume_rejects_non_boolean_allow_submit(self):
        self.interrupt()
        for value in (1, "true", None):
            with self.subTest(value=value), self.assertRaises(PlatformError):
                self.resume(allow_submit=value)
        self.assertEqual(self.posts(), 1)

    def test_async_resume_rejects_native_super_request(self):
        self.interrupt()
        paths = self.runtime.services.workspace.batch_paths(self.runner["batch_id"], "production")
        request = read_json(paths["request"])
        request["type"] = "SUPER"
        atomic_write_json(paths["request"], request)
        progress = read_json(paths["progress"])
        progress["request_sha256"] = file_sha256(paths["request"])
        atomic_write_json(paths["progress"], progress)
        with self.assertRaises(PlatformError):
            self.resume()
        self.assertEqual(self.posts(), 1)

    def test_async_resume_remains_forbidden_for_read_only_and_guarded_gateways(self):
        for options in ({"read_only": True}, {"orchestration_guarded": True}):
            with self.subTest(options=options), self.assertRaises(GatewayError):
                Gateway(**options).call("enqueue_simulation_resume", **self.runner)

    def test_zero_allocation_cannot_start_a_recovery_reader(self):
        from dataclasses import replace
        self.interrupt()
        self.runtime.task.binding = replace(self.runtime.task.binding, slots=0)
        with self.assertRaisesRegex(PlatformError, "admitted capacity"):
            self.resume()
        self.assertEqual(self.posts(), 1)

    @patch("alpha_research.integrations.brain.runtime.transport.time.sleep")
    def test_proven_unsubmitted_resume_reuses_intent_and_budget_until_readback(self, sleep):
        from requests import ConnectTimeout
        root = Path(self.tmp.name).resolve()
        path = root / "domain" / "simulation_intent.json"
        gateway = Mock()
        gateway.call.side_effect = lambda command, **params: self.runtime.dispatch(command, params)
        budget = SimulationBudget(root, owner="one", limit=1)
        coordinator = SimulationCoordinator(gateway=gateway, intents=IntentRepository(root), budget=budget)
        request = self._request()
        runner = {key: self.runner[key] for key in ("case_key", "run_id", "batch_id", "label")}
        coordinator.prepare(path, workflow="regular", run_id=runner["run_id"], batch_id=runner["batch_id"],
            request={key: request[key] for key in ("variants", "dataset_id", "label")},
            settings=fixtures.SETTINGS, metadata={"runner": runner})
        self.client.post_error = ConnectTimeout()
        with self.assertRaises(PlatformNetworkError):
            coordinator.submit(path, response_path=path.parent / "handle.json", deferred=True)
        before = path.read_bytes()
        self.client.post_error = None
        arguments = {"response_path": path.parent / "response.json", "receipt_path": path.parent / "readback.json",
                     "handle_path": path.parent / "handle.json", "deferred": True}
        inspected, receipt = coordinator.reconcile(path, **arguments)
        self.assertEqual(inspected.result["status"], "UNSUBMITTED")
        self.assertIsNone(receipt)
        self.assertEqual(path.read_bytes(), before)
        queued, _ = coordinator.reconcile(path, **arguments, allow_submit=True)
        self.assertEqual(path.read_bytes(), before)
        collected = self.collect(queued.result)
        response = coordinator.record_response(path, collected["result"], response_path=arguments["response_path"])
        coordinator.accept_readback(path, response, receipt_path=arguments["receipt_path"])
        self.assertEqual(coordinator.intents.load(path).status, "READ_BACK")
        self.assertEqual(budget.snapshot()["used"], 1)
        self.assertEqual(self.posts(), 5)

    def test_real_group_recovery_preserves_unknown_and_charges_only_queued_sibling(self):
        from alpha_research.workflows.regular.field_pipeline import FieldPipelineFactory
        from alpha_research.workflows.regular.batch_context import BatchContext
        from alpha_research.workflows.regular.batch_repository import BatchRepository
        from alpha_research.workflows.regular.recovery import BatchRecoveryService
        from alpha_research.workflows.regular.simulation import RegularSimulationService
        from alpha_research.workflows.regular.errors import BatchRecoveryRequired

        root = Path(self.tmp.name).resolve()
        batch = root / "runs" / "20261207_120000_aaaaaaaa"
        gateway = Mock(supports_deferred_simulations=True)
        def call(command, **params):
            try:
                return self.runtime.dispatch(command, params)
            except PlatformNetworkError as exc:
                raise GatewayError("fixture network", code=exc.recovery_code) from exc
        gateway.call.side_effect = call
        budget = SimulationBudget(root, owner="group-test", limit=9)
        coordinator = SimulationCoordinator(gateway=gateway, intents=IntentRepository(root), budget=budget)
        completion, cache, evidence, batches = Mock(), Mock(), Mock(), Mock()
        evidence.read_case.return_value = {"contenders": {}}
        def complete(child, prereg, alpha_ids, *args, **kwargs):
            result = {"dataset_id": prereg["dataset_id"], "scope": prereg["scope"],
                      "alpha_ids": alpha_ids, "candidate_status": "PENDING_FULL_GATE",
                      "attribution_status": "unresolved"}
            atomic_write_json(child / "results.json", result)
            return result
        completion.complete.side_effect = complete
        simulation = RegularSimulationService(coordinator=coordinator, cache=cache, completion=completion)
        recovery = BatchRecoveryService(runs_root=root / "runs", config={}, decisions=Mock(),
            stop_flag=None, simulation_cache=cache, simulation=simulation, case_evidence=evidence,
            cases=Mock(), completion=completion, attribution=Mock())
        context = BatchContext.from_record(batch, {
            "objective": "fixture", "research_id": "regular:campaign:" + "a" * 32,
            "dataset_id": "analyst69", "scope": fixtures.SETTINGS,
            "research_type": "REGULAR", "platform_case_key": "case_1", "platform_run_id": "run_1",
            "started_at": "fixture", "dataset_selection": {}, "fields": [{"id": "field_a"}],
            "operators": [], "operator_catalog": [], "field_research": True,
        })
        BatchRepository(batch).capture_inputs(context)
        factory = FieldPipelineFactory(gateway=gateway, simulation=simulation, simulation_cache=cache,
            batches=batches, recovery=recovery, case_evidence=evidence, stop_flag=None, slots=2)
        pipeline = factory.create(batch, context)
        variants = [{"field_id": "field_a", "expression": f"rank(ts_mean(field_a, {i + 2}))",
                     "reason": "fixture", "research": fixtures.RESEARCH} for i in range(9)]
        with patch.object(pipeline.dispatcher, "publish"):
            pipeline.producer.publish(target_fields=["field_a"], variants=variants,
                validation={row["expression"]: {"fields": ["field_a"], "operator_count": 2}
                            for row in variants}, failures=[], final=True)
        plan = pipeline.producer.repository.load_plan()
        self.client.post_error = TimeoutError("lost response")
        pipeline.dispatcher.enqueue(plan["groups"][0])
        original = pipeline.producer.repository.child(1) / "simulation_intent.json"
        before = original.read_bytes()
        self.assertEqual(budget.snapshot()["used"], 8)
        self.client.post_error = None
        pipeline = factory.create(batch, context)  # Explicit restart uses the same original identities.
        with self.assertRaises(BatchRecoveryRequired):
            pipeline.recovery.recover_and_qualify(plan, resume_published=True)
        saved = read_json(batch / "results.json")
        self.assertEqual(saved["alpha_ids"], ["A1"])
        self.assertEqual(saved["field_research_status"], "unresolved")
        self.assertEqual(saved["pending_groups"][0]["group"], 1)
        self.assertEqual(original.read_bytes(), before)
        self.assertEqual(budget.snapshot()["used"], 9)
        self.assertEqual(self.posts(), 2)
        batches.finish_field_batch.assert_not_called()
        self.assertEqual(simulation.intent(pipeline.producer.repository.child(2))["status"], "READ_BACK")


if __name__ == "__main__":
    unittest.main()
