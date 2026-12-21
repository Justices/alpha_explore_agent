"""Offline contract tests for simultaneous Dataset production and field decisions."""
from concurrent.futures import ThreadPoolExecutor, wait
from copy import copy, deepcopy
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace
from threading import Barrier, Event, Lock
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from alpha_research.agents.decisions import DecisionIdentity, DecisionRequest
from alpha_research.agents.governance import ModelBudgetError
from alpha_research.agents.model_contracts import ModelError, ProviderResponse
from alpha_research.agents.reasoner import ResearchReasoner
from alpha_research.agents.router import RoleRouter
from alpha_research.application.model_factory import build_model_invocations, build_model_provider
from alpha_research.progress import progress_destination
from alpha_research.simulation.queue import SimulationQueue
from alpha_research.state.store import atomic_write_json, read_json
from alpha_research.workflows.regular.campaign.aggregate import RegularCampaign
from alpha_research.workflows.regular.campaign.contracts import _now, completed_item_indexes
from alpha_research.workflows.regular.errors import FieldPacketModelError
from alpha_research.workflows.regular.field_pipeline.common import (
    ANCHOR_PACKING, generation_ranges, field_generation_progress,
)
from alpha_research.workflows.regular.semantic_analysis import prepare_semantics, load_semantics
from alpha_research.workflows.regular.semantic_field_plan import POLICY as FIELD_POLICY, run_field_packets
from tests import test_campaign_model_isolation as fixtures, test_semantic_analysis as semantics
from tests.test_agent_runtime_concurrency import role_config
from tests.test_model_transaction_boundary import POLICY


class ParallelCampaignTests(unittest.TestCase):
    execute_batch = fixtures.CampaignModelIsolationTests.execute_batch
    run_campaign = fixtures.CampaignModelIsolationTests.run_campaign

    def setUp(self):
        fixtures.CampaignModelIsolationTests.setUp(self)
        self.gateway.slots = self.execution.simulation_slots = 1
        self.batches.for_dataset = self.fork
        self.batches.recovered = True
        self.lock = Lock()
        self.snapshots = []
        self.first = Barrier(3, timeout=12)

    def fork(self):
        worker = copy(self.batches)

        def run(spec, **kwargs):
            dataset = spec.dataset_id
            with self.lock:
                worker.calls.append(dataset)
                n = worker.calls.count(dataset)
            batch = self.root / "runs/USA/D1/U" / dataset / str(n)
            worker.active_batch_path = batch
            atomic_write_json(batch / "batch_context.json", {
                "objective": spec.objective, "research_id": spec.research_id,
                "started_at": _now(), "scope": spec.scope_override, "dataset_id": dataset,
            })
            atomic_write_json(batch / "field_research_plan.json", {
                "schema_version": 2, "generation_progress": {}, "generation_complete": False})
            if n == 1:
                self.first.wait()
                _, snapshot = self.repository.load(spec.research_id.split(":")[-1])
                self.snapshots.append(snapshot)
                self.first.wait()
            if self.fault:
                self.fault(dataset, n)
            return worker.result(batch)

        worker.execute = run
        return worker

    def test_one_slot_still_schedules_every_dataset_before_any_result(self):
        result = self.run_campaign(max_batches=2)
        self.assertEqual(len(self.snapshots), 3)
        for state in self.snapshots:
            self.assertEqual([r["attempt"] for r in state["running_batches"]], [1, 2, 3])
            self.assertEqual(state["budget"]["reserved"]["batches"], 3)
            self.assertEqual(RegularCampaign(state).settled_attempts(), set())
            self.assertEqual(completed_item_indexes(state), set())
        self.assertEqual(result["budget"]["used"]["batches"], 6)
        self.assertEqual(result["budget"]["reserved"]["batches"], 0)
        self.assertEqual(sorted((row["attempt"], row["dataset_id"]) for row in result["completed"]),
                         list(enumerate(self.datasets * 2, 1)))
        self.assertEqual(self.batches.resumes, [])
        duplicate = deepcopy(self.snapshots[0])
        duplicate["running_batches"][1] = duplicate["running_batches"][0]
        with self.assertRaises(ValueError):
            RegularCampaign(duplicate)

    def test_fault_keeps_exact_original_directory_siblings_continue(self):
        def fault(dataset, n):
            if dataset == "bravo" and n == 1:
                raise ModelError("field packet failed")
        self.fault = fault
        first = self.run_campaign(max_batches=2)
        self.assertEqual(first["budget"]["used"]["batches"], 4)
        self.assertEqual(len(first["pending_batches"]), 1)
        pending = first["pending_batches"][0]
        self.assertEqual((pending["attempt"], Path(pending["batch_dir"]).parent.name), (2, "bravo"))
        final = self.run_campaign(max_batches=2, resume_campaign_id=first["campaign_id"])
        self.assertEqual(self.batches.resumes, [pending["batch_dir"]])
        self.assertEqual(final["budget"]["used"]["batches"], 6)
        self.assertCountEqual(self.batches.calls, self.datasets * 2)

    def test_campaign_reports_field_checkpoint_instead_of_expression_generation(self):
        def fail(index):
            raise ModelError("private-provider-fixture")

        def fault(dataset, n):
            if dataset == "bravo":
                run_field_packets(fail, self.fail, 7, 8, parallel=True, dataset=dataset,
                                  workflow="regular", stopped=lambda: False)

        self.fault = fault
        result = self.run_campaign(max_batches=1)
        self.assertEqual(result["budget"]["used"]["batches"], 2)
        self.assertEqual(result["budget"]["reserved"]["batches"], 1)
        pending, = result["pending_batches"]
        self.assertEqual(pending["recovery_code"], "DATASET_RECOVERY_REQUIRED")
        reason = pending["reason"]
        self.assertIn("字段语义分析中断", reason)
        self.assertIn("已保存 7/8 包", reason)
        self.assertIn("第 8 包", reason)
        self.assertNotIn("表达式生成中断", reason)
        self.assertNotIn("private-provider-fixture", reason)
        self.assertNotIn("回测执行证据", reason)

    def test_crash_recovers_each_worker_once_without_repeating_fresh_work(self):
        def interrupt(dataset, n):
            raise KeyboardInterrupt()
        self.fault = interrupt
        with self.assertRaises(KeyboardInterrupt):
            self.run_campaign(max_batches=1)
        cid = self.snapshots[0]["campaign_id"]
        _, saved = self.repository.load(cid)
        self.assertEqual(len(saved["running_batches"]), 2)
        self.assertEqual(saved["budget"]["reserved"]["batches"], 3)
        self.fault = None
        final = self.run_campaign(max_batches=1, resume_campaign_id=cid)
        self.assertCountEqual(self.batches.calls, self.datasets)
        self.assertCountEqual([Path(batch).parent.name for batch in self.batches.resumes], self.datasets)
        self.assertEqual(final["budget"]["reserved"]["batches"], 0)
        self.assertEqual(final["budget"]["used"]["batches"], 3)

    def test_unstarted_worker_has_no_spent_budget_on_resume(self):
        self.run_campaign(max_batches=1)
        campaign = RegularCampaign(self.snapshots[0])
        state = campaign.record
        state["running_batches"][1]["started_at"] = "2099-01-01T00:00:00+00:00"
        self.execution.recovery.reconcile_running(campaign, set())
        self.assertEqual(state["held_attempts"], [2])
        self.assertEqual(state["budget"]["reserved"]["batches"], 2)
        self.assertEqual(RegularCampaign(state).settled_attempts(), set())


class ParallelFieldTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.research = "regular:campaign:" + "a" * 32
        self.identity = DecisionIdentity.for_research(self.research, dataset_id="analyst",
                                                      batch_dir=self.root / "batch")

    def request(self, index):
        return DecisionRequest.create("analyze_field_semantics", {
            "dataset_id": "analyst", "round_index": index, "target_field_ids": [f"f{index}"]
        }, identity=self.identity)

    def test_codex_chunks_ten_misses_even_with_large_shared_context_and_four_workers(self):
        config = role_config()
        config["backends"]["lead"] = {"provider": "codex_cli", "session": "semantic_ephemeral"}
        config["task_roles"]["construct_field_expressions"] = "executor"
        calls = []

        def complete(request):
            if request.task == "analyze_field_semantics":
                calls.append((request.context["round_index"], request.context["target_field_ids"]))
            return ProviderResponse.create(semantics.decision(request.task, request.context).decision)

        router = RoleRouter(config, backend_factory=lambda cfg: SimpleNamespace(complete=complete))
        recorder = build_model_invocations(router, self.root)
        knowledge, packs = Mock(), Mock()
        knowledge.build_pack.side_effect = lambda task, context: {
            "schema_version": 1, "task": task, "l1_rules": ["x" * 20000],
            "l2_field_notes": [], "l2_operator_notes": [], "l3_evidence": [],
            "l2_lookup_gaps": {"field_ids": sorted(context.get("target_field_ids", [])),
                               "operator_names": []}}
        packs.retain.return_value = {"source_ref": "fixture"}
        decisions = ResearchReasoner(knowledge, recorder, packs)
        ctx = semantics.context(self.identity.batch_dir, 23)
        ctx.research_id = self.research
        ctx.semantic_request_policy = FIELD_POLICY
        ctx.memory_account_namespace = "b" * 64
        profile, digest = prepare_semantics(ctx, decisions, self.identity)
        ids = [f"f{i}" for i in range(23)]
        self.assertEqual(sorted(calls), [(0, ids[:10]), (1, ids[10:20]), (2, ids[20:])])
        self.assertEqual([row["field_id"] for row in profile["fields"]], ids)
        self.assertEqual(load_semantics(ctx, digest), profile)
        self.assertFalse(decisions.prefers_fixed_field_packets("construct_field_expressions"))
        calls.clear()
        other = deepcopy(ctx)
        other.batch_dir = self.root / "other"
        other.fields[1]["description"] = "Revised forecast"
        other.fields[12]["description"] = "New evidence"
        prepare_semantics(other, decisions, self.identity.for_batch(other.batch_dir))
        # The 21 cache hits occupy their own frozen prefix. Model calls
        # keep the plan index, even when only one request is dispatched.
        self.assertEqual(calls, [(21, ["f1", "f12"])])
        frozen = read_json(other.batch_dir / "dataset_semantic_profile.json")["field_plan"]
        self.assertEqual([e["kind"] for e in frozen["entries"]], ["cached"] * 21 + ["model"])
        calls.clear()
        other.batch_dir = self.root / "all-cached"
        other.fields.reverse()
        prepare_semantics(other, decisions, self.identity.for_batch(other.batch_dir))
        self.assertEqual(calls, [])
        frozen = read_json(other.batch_dir / "dataset_semantic_profile.json")["field_plan"]
        self.assertEqual([e["kind"] for e in frozen["entries"]], ["cached"] * 23)

    def test_codex_frozen_plan_survives_interruption_and_rejects_repacking(self):
        from alpha_research.state.fingerprint import fingerprint_json
        from alpha_research.workflows.regular.errors import BatchRecoveryRequired, ResearchError
        ctx = semantics.context(self.identity.batch_dir, 80)
        ctx.semantic_request_policy = FIELD_POLICY
        ctx.memory_account_namespace = "b" * 64
        calls = []

        def decide(task, request, **kwargs):
            if task == "analyze_field_semantics":
                calls.append(request["target_field_ids"])
            return semantics.decision(task, request)

        adapter = SimpleNamespace(decide=decide, prefers_fixed_field_packets=lambda task: True)
        with self.assertRaises(ResearchError):
            prepare_semantics(ctx, adapter, None, stopped=lambda: len(calls) == 1)
        path = ctx.batch_dir / "dataset_semantic_profile.json"
        record = read_json(path)
        self.assertEqual([len(e["field_ids"]) for e in record["field_plan"]["entries"]], [10] * 8)
        adapter.prefers_fixed_field_packets = self.fail
        prepare_semantics(ctx, adapter, None)
        self.assertEqual(calls, [[f"f{i}" for i in range(start, start + 10)]
                                 for start in range(0, 80, 10)])
        record["field_plan"]["packing"] = "parallel_v1"
        record["field_plan_sha256"] = fingerprint_json(record["field_plan"])
        atomic_write_json(path, record)
        with self.assertRaises(BatchRecoveryRequired):
            prepare_semantics(ctx, adapter, None)

    def test_late_success_preserves_prefix_and_identifies_each_failed_call_without_reissue(self):
        provider = build_model_provider({"provider": "codex_cli", "session": "semantic_ephemeral"},
                                        environ={})
        recorder = build_model_invocations(provider, self.root, governance=POLICY)
        observed_failure = Event()
        saved = []

        def collect(*args, **kwargs):
            done, pending = wait(*args, **kwargs)
            if any(job.exception() for job in done):
                observed_failure.set()
            return done, pending

        def cli(args, *, input, **kwargs):
            if json.loads(input)["context"]["round_index"] == 56:
                self.assertTrue(observed_failure.wait(15))
                return subprocess.CompletedProcess(args, 0, '\n'.join([
                    '{"type":"item.completed","item":{"type":"agent_message","text":"{}"}}',
                    '{"type":"turn.completed"}']), "")
            return subprocess.CompletedProcess(args, 1, "", "private-provider-fixture")

        def analyze(index):
            return recorder.invoke(self.request(index))

        events = self.root / "progress.jsonl"
        with (patch("alpha_research.integrations.model.providers.cli.resolve_cli_executable",
                    return_value="offline"),
              patch("subprocess.run", side_effect=cli) as transport,
              patch("alpha_research.workflows.regular.semantic_field_plan.wait", collect),
              progress_destination(events)):
            with self.assertRaises(FieldPacketModelError) as failed:
                run_field_packets(analyze, lambda i, result: saved.append(i), 56, 80, parallel=True,
                                  dataset="analyst", workflow="regular", stopped=lambda: False)
            self.assertEqual(saved, [56])
            self.assertEqual(transport.call_count, 4)
            self.assertEqual(recorder.usage_status(self.research)["failed"], 3)
            detail = failed.exception.summary
            self.assertIn("已保存 57/80 包", detail)
            self.assertIn("第 58、59、60 包", detail)
            self.assertIn("CLI_EXIT_UNCLASSIFIED", detail)
            self.assertIn("退出码 1", detail)
            self.assertNotIn("private-provider-fixture", detail)
            messages = [json.loads(line) for line in events.read_text(encoding="utf-8").splitlines()]
            failures = [row["message"] for row in messages if row.get("phase") == "model_failed"]
            self.assertEqual(len(failures), 3)
            success, = [row for row in messages if row.get("phase") == "model_completed"]
            self.assertIn("第 57 包", success["message"])
            self.assertGreater(messages.index(success), next(
                i for i, row in enumerate(messages) if row.get("phase") == "model_failed"))
            failed_ids = {}
            for path in (self.identity.batch_dir / "model_calls").glob("*.record.json"):
                audit = read_json(path)
                if audit["status"] != "error":
                    continue
                number = read_json(Path(audit["context_ref"]))["round_index"] + 1
                failed_ids[number] = audit["call_id"]
            self.assertEqual(set(failed_ids), {58, 59, 60})
            for number, call_id in failed_ids.items():
                self.assertTrue(any("analyst" in msg and f"第 {number} 包" in msg and
                                    call_id[:8] in msg and "CLI_EXIT_UNCLASSIFIED" in msg
                                    for msg in failures))
            self.assertIn(failed_ids[58][:8], detail)
            with self.assertRaises(FieldPacketModelError) as blocked:
                run_field_packets(analyze, self.fail, 57, 58, parallel=False, dataset="analyst",
                                  workflow="regular", stopped=lambda: False)
            self.assertIn("未重发", blocked.exception.summary)
            self.assertIn(failed_ids[58][:8], blocked.exception.summary)
            self.assertEqual(transport.call_count, 4)
            self.assertEqual(recorder.usage_status(self.research)["failed"], 3)
            self.assertNotIn("private-provider-fixture", events.read_text(encoding="utf-8"))

    def test_later_success_is_not_counted_as_committed_or_failed(self):
        def analyze(index):
            if index in (1, 3):
                raise ModelError("private")
            return index

        saved = []
        with self.assertRaises(FieldPacketModelError) as failed:
            run_field_packets(analyze, lambda i, row: saved.append(i), 0, 4, parallel=True,
                              dataset="analyst", workflow="regular", stopped=lambda: False)
        self.assertEqual(saved, [0])
        self.assertEqual(str(failed.exception), "private")
        self.assertNotIn("private", failed.exception.summary)
        self.assertIn("已保存 1/4 包", failed.exception.summary)
        self.assertIn("第 2、4 包", failed.exception.summary)
        self.assertIsInstance(failed.exception.__cause__, ModelError)

    def test_router_and_ledger_overlap_fields_preserve_locks_and_replay_exactly(self):
        entered, release = Barrier(3, timeout=15), Event()
        calls = []

        def complete(invocation):
            calls.append(invocation.context["round_index"])
            entered.wait()
            if not release.wait(15):
                raise AssertionError("provider not released")
            return ProviderResponse.create({"field": invocation.context["round_index"]})

        config = role_config()
        config["task_roles"]["analyze_field_semantics"] = "lead"
        router = RoleRouter(config, backend_factory=lambda cfg: SimpleNamespace(complete=complete))
        recorder = build_model_invocations(router, self.root, governance=POLICY)
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = [pool.submit(recorder.invoke, self.request(i)) for i in range(2)]
            try:
                entered.wait()
                self.assertEqual(recorder.usage_status(self.research)["unresolved"], 2)
                outsider = build_model_invocations(router, self.root, governance=POLICY)
                with self.assertRaisesRegex(ModelError, "another model call"):
                    outsider.invoke(self.request(2))
            finally:
                release.set()
            self.assertEqual([job.result().decision for job in jobs], [{"field": 0}, {"field": 1}])
        self.assertEqual(recorder.usage_status(self.research)["successful"], 2)
        self.assertEqual(len(read_json(self.identity.batch_dir / "model_call_manifest.json")["calls"]), 2)
        for index in range(2):
            self.assertTrue(recorder.invoke(self.request(index)).replayed)
        self.assertCountEqual(calls, [0, 1])
        recorder.budget.reserve(self.research, "f" * 32, task="analyze_field_semantics", dataset_id="analyst")
        with self.assertRaises(ModelBudgetError):
            recorder.invoke(self.request(3))

    def test_persistent_provider_bindings_and_unbound_evidence_are_dataset_local(self):
        paths = []
        def complete(request):
            paths.append(request.thread_path)
            return ProviderResponse.create({"ok": True})
        recorder = build_model_invocations(SimpleNamespace(config={"provider": "codex_cli"},
                                           complete=complete), self.root, governance=POLICY)
        identities = [DecisionIdentity.for_research(self.research, dataset_id=name)
                      for name in ("analyst", "news")]
        results = [recorder.invoke(DecisionRequest.create("choose_scope", {
            "dataset_id": identity.campaign_dataset_id}, identity=identity)) for identity in identities]
        for identity, result in zip(identities, results):
            bound = recorder.attach_batch(identity, self.root / identity.campaign_dataset_id)
            self.assertEqual([r[0]["call_id"] for r in recorder.journal.calls_for(bound)], [result.call_id])
        for i in range(2):
            recorder.invoke(self.request(i))
        self.assertEqual(len(set(paths)), 4)
        self.assertNotIn(None, paths)

    def test_small_pool_overlaps_and_commits_in_original_order_with_cache(self):
        context = semantics.context(self.identity.batch_dir, 4)
        context.research_id = self.research
        context.semantic_request_policy = FIELD_POLICY
        context.memory_account_namespace = "b" * 64
        barrier = Barrier(4, timeout=12)
        late = Event()
        finished = []
        def decide(task, request, **kwargs):
            if task == "analyze_field_semantics":
                barrier.wait()
                i = request["round_index"]
                if i == 0 and not late.wait(10):
                    raise AssertionError("independent field blocked by first result")
                finished.append(i)
                if i == 3:
                    late.set()
            return semantics.decision(task, request)
        adapter = Mock()
        adapter.decide.side_effect = decide
        profile, digest = prepare_semantics(context, adapter, self.identity)
        self.assertLess(finished.index(3), finished.index(0))
        self.assertEqual([row["field_id"] for row in profile["fields"]], ["f0", "f1", "f2", "f3"])
        self.assertEqual(load_semantics(context, digest), profile)
        adapter.reset_mock()
        self.assertEqual(prepare_semantics(context, adapter, self.identity)[0], profile)
        adapter.decide.assert_not_called()

    def test_lost_checkpoint_replays_out_of_order_responses_without_provider_retry(self):
        context = semantics.context(self.identity.batch_dir, 4)
        context.research_id = self.research
        context.semantic_request_policy = FIELD_POLICY
        context.memory_account_namespace = "b" * 64
        calls = []
        barrier = Barrier(4, timeout=20)

        def complete(request):
            calls.append(request.task)
            if request.task == "analyze_field_semantics":
                barrier.wait()
            return ProviderResponse.create(semantics.decision(request.task, request.context).decision)

        recorder = build_model_invocations(SimpleNamespace(config={"provider": "mock"}, complete=complete),
                                           self.root, governance=POLICY)
        adapter = SimpleNamespace(decide=lambda task, request, identity:
                                  recorder.invoke(DecisionRequest.create(task, request, identity=identity)))

        def interrupt(path, record):
            if path.name == "dataset_semantic_profile.json" and record["profile"]["fields"]:
                raise OSError("lost prefix checkpoint")
            atomic_write_json(path, record)

        with patch("alpha_research.workflows.regular.semantic_field_plan.atomic_write_json", side_effect=interrupt):
            with self.assertRaisesRegex(OSError, "lost prefix checkpoint"):
                prepare_semantics(context, adapter, self.identity)
        self.assertEqual(len(calls), 5)
        profile, digest = prepare_semantics(context, adapter, self.identity)
        self.assertEqual(load_semantics(context, digest), profile)
        self.assertEqual(recorder.usage_status(self.research)["successful"], 5)
        self.assertEqual(len(calls), 5)

    def test_stable_packet_membership_is_preserved_during_overlap(self):
        context = semantics.context(self.identity.batch_dir, 9)
        context.research_id = self.research
        split = Barrier(2, timeout=12)
        packets = {}
        def decide(task, request, **kwargs):
            if task == "analyze_field_semantics":
                packets[request["round_index"]] = list(request["target_field_ids"])
                split.wait()
            return semantics.decision(task, request)
        adapter = SimpleNamespace(decide=decide)
        profile, digest = prepare_semantics(context, adapter, self.identity)
        self.assertEqual(packets, {0: [f"f{i}" for i in range(8)], 1: ["f8"]})
        self.assertEqual(load_semantics(context, digest), profile)

    def test_skips_do_not_fragment_a_small_production_packet(self):
        fields = list("abcdefghij")
        selected = set("abehi")
        generation = field_generation_progress(None, len(fields))
        self.assertEqual(list(generation_ranges(fields, selected, generation)), [(0, 4), (4, 8), (8, 10)])
        generation["packing"] = ANCHOR_PACKING
        self.assertEqual(list(generation_ranges(fields[:5], set("abe"), generation)), [(0, 5)])
        self.assertEqual(list(generation_ranges(fields, selected, generation)), [(0, 8), (8, 10)])


class TaskSlotTests(unittest.TestCase):
    def test_racing_dispatchers_recheck_the_last_slot_before_reservation(self):
        gate, both_ready = Lock(), Barrier(2, timeout=10)
        outstanding, events = [], []
        class Queue:
            admission = SimulationQueue.admission
            submission_lock = gate
            deferred = True
            _abort = Event()
            gateway = Mock()

            def stopped(self):
                return False

            def wait_slot(self, **kwargs):
                if not getattr(self, "checked", False):
                    self.checked = True
                    both_ready.wait()
                return {"available": 1}

        def dispatch(index):
            with Queue().admission(ready_head=True):
                self.assertEqual(outstanding, [])
                outstanding.append(index)
                events.append(index)
        snapshots = []
        def capacity(*args, **kwargs):
            snapshots.append(len(outstanding))
            if outstanding:
                outstanding.clear()
                return {"available": 0, "limit": 8}
            return {"available": 1, "limit": 8}
        Queue.gateway.call.side_effect = capacity
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(dispatch, range(2)))
        self.assertEqual(snapshots, [0, 1, 0])
        self.assertCountEqual(events, [0, 1])

class CampaignProductionIntegrationTests(unittest.TestCase):
    def test_two_datasets_produce_and_commit_same_case_while_sharing_one_slot(self):
        from alpha_research.application.regular_composition import build_campaign_execution, build_regular_batch_runner
        from alpha_research.config import default_config
        from alpha_research.orchestration.execution.regular_rehearsal import (
            RegularRehearsalGateway, RegularRehearsalModel,
        )
        from alpha_research.state.records import offline_mock_record_scope

        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name).resolve()
        datasets = ["synthetic_a", "synthetic_b"]
        fields = [f"signal_{n}" for n in range(5)]
        gateway = RegularRehearsalGateway(root, region="USA", dataset_ids=datasets,
                                          category="OTHER", field_ids=fields)
        gateway.supports_deferred_simulations = True
        model = RegularRehearsalModel(fields)
        config = default_config()
        config["scope"].update(region="USA", delay=1)
        original_call, original_model = gateway.call, model.complete
        both_generating, first_post = Barrier(2, timeout=35), Event()
        submissions, jobs = [], {}

        def decide(invocation):
            if invocation.task == "construct_field_expressions":
                both_generating.wait()
                if invocation.context["dataset_id"] == datasets[1]:
                    self.assertTrue(first_post.wait(35), "producer waited for a sibling")
            result = original_model(invocation)
            if invocation.task == "plan_dataset_structures":
                answer = result.decision
                answer["relationships"] = [answer["relationships"][i] for i in (0, 1, 4)]
                return ProviderResponse.create(answer)
            return result

        def platform(command, **params):
            if command == "simulation_slots":
                return {"available": 1 - len(jobs), "limit": 8, "pending": len(jobs)}
            if command == "enqueue_regular_batch":
                self.assertFalse(jobs, "a second task slot was consumed")
                key = params["batch_id"]
                submissions.append((params["dataset_id"], len(params["variants"])))
                jobs[key] = original_call("simulate_batch", **params)
                first_post.set()
                return {"status": "SUBMITTED", "job_id": key}
            if command == "collect_simulation_job":
                key, = params["job_ids"]
                return {"status": "COMPLETE", "job_id": key, "result": jobs.pop(key)}
            return original_call(command, **params)

        with offline_mock_record_scope(), patch.object(gateway, "call", side_effect=platform), \
                patch.object(model, "complete", side_effect=decide):
            batches = build_regular_batch_runner(gateway, model, config, root / "runs", simulation_slots=1)
            report = build_campaign_execution(batches, gateway).execute(
                objective="synthetic parallel research", region="USA", dataset_ids=datasets,
                delay=1, universe="TOP3000", max_batches=1)
        self.assertEqual(submissions, [(dataset, 3) for dataset in datasets], report)
        self.assertEqual(report["batches_completed"], 2, report)
        self.assertEqual(report["budget"]["reserved"]["batches"], 0)
        ledgers = list((root / "runs" / "cases").glob("*.json"))
        self.assertEqual(len(ledgers), 1)
        self.assertCountEqual([b["dataset_id"] for b in read_json(ledgers[0])["batches"]], datasets)
        for row in report["completed"]:
            plan = read_json(Path(row["batch_dir"]) / "field_research_plan.json")
            self.assertEqual(plan["dataset_id"], row["dataset_id"])
            self.assertEqual([group["size"] for group in plan["groups"]], [3])
            self.assertEqual([f["field_id"] for f in plan["field_skips"]], fields[2:4])
