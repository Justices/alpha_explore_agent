"""Offline shared Simulation contracts with real diagnostic intents and budgets."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from alpha_research.domain.simulation_limits import GROUP_SIZE
from alpha_research.errors import BatchRecoveryRequired, ResearchError
from alpha_research.simulation.budget import SimulationBudget
from alpha_research.simulation.coordinator import SimulationCoordinator
from alpha_research.simulation.queue import available_slots
from alpha_research.simulation.repository import IntentRepository
from alpha_research.state.capacity import SlotAllocator, can_allocate, effective_capacity
from alpha_research.state.store import atomic_write_json, read_json
from alpha_research.workflows.regular.field_probe_evidence import has_only_completed_probes
from alpha_research.workflows.regular.probe_dispatcher import ProbeDispatcher
from alpha_research.workflows.regular.probe_groups import probe_groups, validated_probe_prefix
from alpha_research.workflows.regular.recovery import BatchRecoveryService
from alpha_research.workflows.regular.simulation import RegularSimulationService


class DeferredProbes:
    """The other task owns six account slots. Only two can be in flight here."""

    supports_deferred_simulations = True

    def __init__(self):
        self.jobs = {}
        self.requests = {}
        self.events = []
        self.unknown = set()
        self.fail_once = None
        self.after_submit = None
        self.corrupt = False
        self.peak = 0

    def call(self, command, **params):
        if command == "validate_simulation_settings":
            return {}
        if command == "simulation_slots":
            used = len(self.jobs) + len(self.unknown)
            return {"limit": 8, "available": 2 - used, "pending": 6 + used}
        if command in {"enqueue_regular_batch", "enqueue_simulation_resume"}:
            label = params["label"]
            if command == "enqueue_regular_batch":
                if label in self.requests or len(self.jobs) + len(self.unknown) >= 2:
                    raise AssertionError("duplicate POST or slot overrun")
                self.requests[label] = params
                self.events.append(("post", label))
            else:
                if params["allow_submit"] or label not in self.unknown:
                    raise AssertionError("unexpected permission or original job")
                self.events.append(("reader", label))
                self.unknown.remove(label)
            self.jobs[label] = self.requests[label]
            self.peak = max(self.peak, len(self.jobs))
            if self.after_submit:
                self.after_submit(label)
            return {"status": "SUBMITTED", "job_id": label}
        if command == "collect_simulation_job":
            if not params["wait_seconds"]:
                return {"status": "PENDING"}
            label = self.fail_once or params["job_ids"][-1]
            request = self.jobs.pop(label)
            if label == self.fail_once:
                self.fail_once = None
                self.unknown.add(label)
                self.events.append(("unknown", label))
                return {"status": "UNRESOLVED", "job_id": label,
                        "error_code": "SIMULATION_OUTCOME_UNKNOWN"}
            self.events.append(("read", label))
            rows = [{"alpha_id": v["name"], "details": {"id": v["name"]},
                     "success": True, "expression": v["expression"]} for v in request["variants"]]
            if self.corrupt:
                rows[0]["expression"] = "wrong"
            return {"status": "COMPLETE", "job_id": label, "result": {"results": rows}}
        raise AssertionError(command)


class PrestudyQueueTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.batch = self.root / "20261217_130000_12345678"
        self.stop = self.root / "stop"
        self.gateway = DeferredProbes()
        self.budget = SimulationBudget(self.root, owner="prestudy", limit=35)
        self.coord = SimulationCoordinator(
            gateway=self.gateway, intents=IntentRepository(self.root),
            budget=self.budget, stop_token=self.stop,
        )
        self.cache = Mock()
        self.simulation = RegularSimulationService(coordinator=self.coord, cache=self.cache, completion=None)
        recovery = BatchRecoveryService(
            runs_root=self.root, config={}, decisions=None, stop_flag=self.stop, cases=None,
            simulation_cache=self.cache, simulation=self.simulation, case_evidence=None,
            completion=None, attribution=None,
        )
        self.restore = recovery.restore_probe
        self.ctx = SimpleNamespace(
            batch_dir=self.batch, research_id="test", field_prestudy={"count": 3},
            platform_binding=SimpleNamespace(case_key="case", run_id="run"),
            dataset_id="dataset", scope={"region": "USA", "universe": "TOP3000", "delay": 1,
                "truncation": 0.08, "pasteurization": "ON", "unit_handling": "VERIFY",
                "nan_handling": "OFF", "max_trade": "OFF"},
        )
        research = {key: "prior evidence" for key in (
            "idea", "data_rationale", "operator_rationale", "field_relationship",
            "settings_rationale", "expected_behavior", "failure_criterion",
        )}
        self.probes = [{"expression": f"rank(field_{i})", "research": research} for i in range(35)]
        atomic_write_json(self.batch / "probe_plan.json", {"probes": self.probes})

    def dispatcher(self):
        return ProbeDispatcher(context=self.ctx, execution_context=None, gateway=self.gateway,
                               simulation=self.simulation, cache=self.cache, slots=2,
                               stop_flag=self.stop, restore_probe=self.restore)

    def test_faster_second_group_releases_one_slot_and_order_survives(self):
        dispatcher = self.dispatcher()
        output = dispatcher.run(self.probes)
        self.assertEqual(self.gateway.peak, 2)
        self.assertEqual(self.gateway.events[:4], [
            ("post", "probe_1"), ("post", "probe_2"), ("read", "probe_2"), ("post", "probe_3"),
        ])
        self.assertEqual([len(p["variants"]) for p in self.gateway.requests.values()], [8, 8, 8, 8, 3])
        self.assertEqual([item["simulation"]["expression"] for item in output],
                         [item["expression"] for item in self.probes])
        self.assertFalse(dispatcher.jobs)
        self.assertEqual(self.budget.snapshot()["used"], 35)
        self.assertTrue(has_only_completed_probes(self.batch, self.coord.intents, self.coord.receipts))
        self.assertTrue((self.batch / "probe_5_handle.json").is_file())
        self.assertFalse((self.batch / "simulation_intent.json").exists())
        self.assertFalse((self.batch / "execution").exists())
        self.assertEqual(len(self.dispatcher().run(self.probes)), 35)
        self.assertEqual(len(self.gateway.events), 10)
        self.assertEqual(self.budget.snapshot()["used"], 35)

    def test_unknown_keeps_one_slot_then_resumes_only_its_original_reader(self):
        self.gateway.fail_once = "probe_1"
        with self.assertRaises(BatchRecoveryRequired):
            self.dispatcher().run(self.probes)
        states = validated_probe_prefix(self.ctx, probe_groups(self.probes))
        self.assertEqual(states["probe_1"], "OUTCOME_UNKNOWN")
        self.assertEqual(list(states.values()).count("READ_BACK"), 4)
        self.assertFalse(has_only_completed_probes(self.batch, self.coord.intents, self.coord.receipts))
        self.assertEqual(self.budget.snapshot()["used"], 35)
        self.assertEqual(len(self.dispatcher().run(self.probes)), 35)
        self.assertEqual(self.gateway.events[-2:], [("reader", "probe_1"), ("read", "probe_1")])
        self.assertEqual(self.budget.snapshot()["used"], 35)
        self.assertTrue(has_only_completed_probes(self.batch, self.coord.intents, self.coord.receipts))

    def test_stop_drains_only_active_jobs_then_original_prefix_is_checked_before_new_posts(self):
        self.gateway.after_submit = lambda label: self.stop.touch() if label == "probe_2" else None
        with self.assertRaises(ResearchError):
            self.dispatcher().run(self.probes)
        self.assertFalse(self.gateway.jobs)
        self.assertEqual(self.budget.snapshot()["used"], 2 * GROUP_SIZE)
        self.assertEqual(len(self.gateway.requests), 2)
        self.stop.unlink()
        ref = self.batch / "probe_2_intent.json"
        original = read_json(ref)
        damaged = read_json(ref)
        damaged["metadata"]["runner"]["label"] = "probe_1"
        atomic_write_json(ref, damaged)
        before = list(self.gateway.events)
        with self.assertRaisesRegex(ResearchError, "differs from locked research evidence"):
            self.dispatcher().run(self.probes)
        self.assertEqual(self.gateway.events, before)
        ref.unlink()
        with self.assertRaisesRegex(BatchRecoveryRequired, "orphaned"):
            self.dispatcher().run(self.probes)
        atomic_write_json(ref, original)
        self.assertEqual(len(self.dispatcher().run(self.probes)), 35)
        self.assertEqual(self.budget.snapshot()["used"], 35)

    def test_mismatched_results_cannot_settle_another_probe(self):
        self.gateway.corrupt = True
        with self.assertRaises(BatchRecoveryRequired):
            self.dispatcher().run(self.probes)
        self.assertFalse(self.gateway.jobs)
        self.assertEqual(len(self.gateway.requests), 2)
        self.assertEqual(self.simulation.intent(self.batch, "probe_2")["status"], "OUTCOME_UNKNOWN")
        self.assertFalse((self.batch / "probe_2_readback.json").exists())

    def test_account_reservations_and_unresolved_occupancy_are_shared(self):
        allocator = SlotAllocator()
        allocator.acquire("research", 6)
        allocations = allocator.snapshot()["allocations"]
        platform = {"pending": 4, "by_task": {"research": 3, "old": 1}}
        self.assertEqual(effective_capacity(allocations, platform), 1)
        self.assertFalse(can_allocate("prestudy", 2, allocations, platform))
        self.assertTrue(can_allocate("prestudy", 1, allocations, platform))
        self.assertTrue(can_allocate("old", 2, allocations, platform))
        self.assertTrue(can_allocate("knowledge", 0, allocations, platform))
        for available in (False, -1, 9):
            gateway = Mock()
            gateway.call.return_value = {"limit": 8, "available": available}
            with self.assertRaises(ResearchError):
                available_slots(gateway)
