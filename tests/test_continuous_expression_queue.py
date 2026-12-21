"""Offline producer/consumer contracts; no BRAIN or model network calls."""

import unittest
from dataclasses import replace
from threading import Event, Thread
from types import SimpleNamespace
from unittest.mock import Mock, patch

from tests import test_streaming_field_recovery as fixtures
from tests import test_research_agent as agent_fixtures
from tests import test_campaign_pending_recovery as campaign_fixtures
from alpha_research.state.store import atomic_write_json, read_json
from alpha_research.workflows.regular.batch_repository import BatchRepository
from alpha_research.workflows.regular.field_plan import FieldPlanService
from alpha_research.workflows.regular.field_pipeline import FieldPipelineFactory
from alpha_research.workflows.regular.errors import ResearchError
from alpha_research.expressions.validator import validate
from alpha_research.application.regular_composition import build_regular_batch_runner
from alpha_research.workflows.regular.batch_context import BatchSpec
from pathlib import Path


class ContinuousExpressionQueueTests(unittest.TestCase):
    def setUp(self):
        fixtures.TestStreamingFieldRecovery.setUp(self)
        self.stop = self.batch.parent / "stop.flag"
        self.fields = [f"field_{i}" for i in range(48)]
        self.rows = {field: {"id": field, "type": "MATRIX", "dataset": {"id": "analyst10"},
                             "description": f"Observed signal {field}"} for field in self.fields}
        import json
        self.context = replace(self.context, field_research=True, field_research_version=3,
                               dataset_selection_json=json.dumps({"description": "Synthetic economic levels"}),
                               fields_json=json.dumps(list(self.rows.values())),
                               operators=("rank", "ts_mean"),
                               operator_catalog_json=json.dumps([
                                   {"name": "rank", "definition": "rank(x)"},
                                   {"name": "ts_mean", "definition": "ts_mean(x,d)"}]))
        BatchRepository(self.batch).capture_inputs(self.context)
        self.catalog = {field: {"type": "MATRIX", "dataset": "analyst10"} for field in self.fields}
        self.factory = FieldPipelineFactory(
            gateway=self.agent.gateway, simulation=self.agent.simulation,
            simulation_cache=self.agent.simulation_cache, batches=self.agent.batches,
            recovery=self.agent.recovery, case_evidence=self.agent.case_evidence,
            stop_flag=self.stop, slots=2,
        )
        self.pipeline = self.factory.create(self.batch, self.context)
        self.decisions = Mock()
        self.service = FieldPlanService(stop_flag=self.stop, decisions=self.decisions,
                                       pipelines=self.factory)
        from alpha_research.orchestration.execution.regular_rehearsal import RegularRehearsalModel
        self.model = RegularRehearsalModel(self.fields)
        self.calls = []
        self.decisions.decide.side_effect = self.decide
        self.agent.case_evidence.read_case.return_value = {}
        self.agent.simulation.coordinator.budget = None
        self.agent.simulation.remaining_budget.return_value = None
        self.addCleanup(patch.stopall)
        patch("alpha_research.workflows.regular.field_plan.platform_settings",
              return_value=self.settings).start()

    def decide(self, task, request, **kwargs):
        from alpha_research.agents.model_contracts import ProviderRequest
        response = self.model.complete(ProviderRequest.create(task, request))
        if task == "construct_field_expressions":
            self.calls.append(request)
        return SimpleNamespace(decision=response.decision,
                               identity=SimpleNamespace(session_id="offline"),
                               call_id=f"offline-{self.decisions.decide.call_count}")

    def construct(self, pipeline=None, prior=None):
        return self.service.construct(
            self.batch, self.context, self.fields, self.rows, self.catalog,
            set(self.context.operators), self.context.operator_catalog,
            {} if prior is None else prior, _pipeline=pipeline)

    def seed_prefix(self, count):
        """Interrupt the actual V3 producer after publishing a verified prefix."""
        def interrupted(task, request, **kwargs):
            if (task == "construct_field_expressions"
                    and request["target_field_ids"][0] == self.fields[count]):
                raise ResearchError("fixture model interruption")
            return self.decide(task, request, **kwargs)
        self.decisions.decide.side_effect = interrupted
        with patch.object(self.pipeline.dispatcher, "publish"):
            with self.assertRaisesRegex(ResearchError, "fixture model interruption"):
                self.construct(self.pipeline)
        path = self.pipeline.producer.repository.plan_path
        plan = self.pipeline.producer.repository.load_plan()
        self.assertEqual(plan["generation_progress"]["next_field_offset"], count)
        self.assertEqual(len(plan["variants"]), count)
        self.assertFalse(plan["generation_complete"])
        self.decisions.reset_mock()
        self.calls.clear()
        self.decisions.decide.side_effect = self.decide
        return path, plan

    def consumer_fixture(self, pipeline):
        pipeline.dispatcher.collect = Mock()
        pipeline.recovery.recover_and_qualify = Mock(return_value={
            "field_research_status": "complete", "child_batches": [],
            "execution_failures": [], "alpha_ids": [],
        })

    def test_resume_finishes_the_original_pool_without_changing_published_groups(self):
        path, plan = self.seed_prefix(16)
        original = {entry["ref"]: (self.batch / entry["ref"]).read_bytes() for entry in plan["groups"]}
        pipeline = self.factory.create(self.batch, self.context)
        consumed = []
        pipeline.dispatcher.enqueue = lambda entry: consumed.append(entry["group"])
        self.consumer_fixture(pipeline)
        with patch.object(self.factory, "create", return_value=pipeline):
            self.service.execute(self.batch, self.context, resume_published=True)
        from alpha_research.workflows.regular.field_pipeline.common import MODEL_FIELD_PACKET_SIZE
        expected_packets = [self.fields[i:i + MODEL_FIELD_PACKET_SIZE]
                            for i in range(16, len(self.fields), MODEL_FIELD_PACKET_SIZE)]
        self.assertEqual([call["target_field_ids"] for call in self.calls], expected_packets)
        saved = read_json(path)
        self.assertTrue(saved["generation_complete"])
        self.assertEqual(len(saved["variants"]), 48)
        self.assertEqual(consumed, list(range(1, len(saved["groups"]) + 1)))
        self.assertEqual([row["size"] for row in saved["groups"]], [4] * 12)
        for ref, data in original.items():
            self.assertEqual((self.batch / ref).read_bytes(), data)
        self.agent.gateway.call.assert_not_called()

    def test_ten_anchor_packets_resume_and_keep_platform_groups_at_eight_or_less(self):
        self.decisions.prefers_fixed_field_packets.side_effect = (
            lambda task: task == "construct_field_expressions")
        path, plan = self.seed_prefix(20)
        self.assertEqual(plan["generation_progress"]["packet_size"], 10)
        self.decisions.prefers_fixed_field_packets.side_effect = self.fail
        pipeline = self.factory.create(self.batch, self.context)
        pipeline.dispatcher.enqueue = Mock()
        self.consumer_fixture(pipeline)
        with patch.object(self.factory, "create", return_value=pipeline):
            self.service.execute(self.batch, self.context, resume_published=True)
        self.assertEqual([call["target_field_ids"] for call in self.calls],
                         [self.fields[20:30], self.fields[30:40], self.fields[40:48]])
        final = read_json(path)
        self.assertTrue(final["generation_complete"])
        self.assertEqual([row["size"] for row in final["groups"]], [8, 2] * 4 + [8])
        self.assertEqual(len(final["variants"]), 48)
        self.agent.gateway.call.assert_not_called()

    def test_resume_input_failure_cannot_leave_a_dispatcher_running(self):
        self.seed_prefix(32)
        pipeline = self.factory.create(self.batch, self.context)
        pipeline.dispatcher.enqueue = Mock()
        pipeline.dispatcher.collect = Mock()
        self.agent.case_evidence.read_case.side_effect = OSError("unreadable case evidence")
        try:
            with patch.object(self.factory, "create", return_value=pipeline):
                with self.assertRaisesRegex(OSError, "unreadable case evidence"):
                    self.service.execute(self.batch, self.context, resume_published=True)
            consumer = pipeline.dispatcher._consumer
            self.assertFalse(consumer and consumer.is_alive())
            pipeline.dispatcher.enqueue.assert_not_called()
        finally:
            pipeline.dispatcher.drain()

    def test_cursor_cannot_skip_fields_without_generation_or_failure_evidence(self):
        from alpha_research.workflows.regular.errors import BatchRecoveryRequired
        path, _ = self.seed_prefix(16)
        plan = read_json(path)
        plan["generation_progress"] = {"next_field_offset": 48, "packet_size": 4}
        atomic_write_json(path, plan)
        self.pipeline.dispatcher.enqueue = Mock()
        self.consumer_fixture(self.pipeline)
        with patch.object(self.factory, "create", return_value=self.pipeline):
            with self.assertRaisesRegex(BatchRecoveryRequired, "generation cursor"):
                self.service.execute(self.batch, self.context, resume_published=True)
        self.decisions.decide.assert_not_called()
        self.pipeline.dispatcher.enqueue.assert_not_called()
        self.assertFalse(read_json(path)["generation_complete"])

    def test_construct_setup_failure_drains_an_already_started_pipeline(self):
        _, plan = self.seed_prefix(32)
        pipeline = self.factory.create(self.batch, self.context)
        pipeline.dispatcher.enqueue = Mock()
        pipeline.dispatcher.collect = Mock()
        pipeline.dispatcher.publish(plan["groups"])
        with self.assertRaises(AttributeError):
            self.service.construct(self.batch, self.context, self.fields, self.rows, {},
                                   {"rank"}, [], None, _pipeline=pipeline, _saved_plan=plan)
        self.assertIsNotNone(pipeline.dispatcher._consumer)
        self.assertFalse(pipeline.dispatcher._consumer.is_alive())
        self.decisions.decide.assert_not_called()

    def test_start_waits_for_inventory_and_slots_consume_while_model_is_busy(self):
        model_busy, release_model, consumed_inventory = Event(), Event(), Event()
        consumed, errors = [], []

        def decide(task, request, **kwargs):
            if task == "construct_field_expressions" and len(self.calls) == 1:
                model_busy.set()
                if not release_model.wait(5):
                    raise RuntimeError("test model release timed out")
                self.stop.touch()
            return self.decide(task, request, **kwargs)

        def consume(entry):
            plan = self.pipeline.producer.repository.load_plan()
            self.assertFalse(plan["generation_complete"])
            self.assertIn(entry, plan["groups"])
            self.assertEqual(entry["size"], 4)
            self.pipeline.producer.repository.load_group(entry)
            consumed.append(entry["group"])
            consumed_inventory.set()

        self.decisions.decide.side_effect = decide
        self.pipeline.dispatcher.enqueue = consume
        self.consumer_fixture(self.pipeline)

        def run():
            try:
                self.construct(self.pipeline)
            except BaseException as exc:
                errors.append(exc)

        worker = Thread(target=run)
        worker.start()
        try:
            self.assertTrue(model_busy.wait(5), errors)
            self.assertTrue(consumed_inventory.wait(5), "first group must dispatch while next model call is blocked")
            self.assertEqual(len(self.calls), 1)
            self.assertEqual(consumed, [1])
        finally:
            release_model.set()
            worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], ResearchError)
        plan = self.pipeline.producer.repository.load_plan()
        self.assertFalse(plan["generation_complete"])
        self.assertEqual(plan["target_field_ids"], self.fields)
        self.agent.gateway.call.assert_not_called()

    def test_full_inventory_pauses_model_calls_until_consumer_takes_work(self):
        consuming, release, full, next_call = Event(), Event(), Event(), Event()
        errors = []
        def decide(task, request, **kwargs):
            if task == "construct_field_expressions" and len(self.calls) == 4:
                next_call.set()
            return self.decide(task, request, **kwargs)

        def consume(entry):
            consuming.set()
            if not release.wait(5):
                raise RuntimeError("test consumer release timed out")

        self.decisions.decide.side_effect = decide
        self.pipeline.dispatcher.enqueue = consume
        self.consumer_fixture(self.pipeline)
        original_refill = self.pipeline.dispatcher.wait_for_refill
        def refill():
            if len(self.calls) == 4 and self.pipeline.dispatcher.queued_count > self.pipeline.dispatcher.slots:
                # One consumer owns group 1, three additional groups are queued.
                full.set()
            return original_refill()
        self.pipeline.dispatcher.wait_for_refill = refill

        def run():
            try:
                self.construct(self.pipeline)
            except BaseException as exc:
                errors.append(exc)

        worker = Thread(target=run)
        worker.start()
        try:
            self.assertTrue(consuming.wait(5), errors)
            self.assertTrue(full.wait(5), errors)
            self.assertFalse(next_call.wait(0.2), "full inventory must not spend another model call")
        finally:
            release.set()
            worker.join(10)
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors, [])
        self.assertTrue(next_call.is_set())
        plan = read_json(self.pipeline.producer.repository.plan_path)
        self.assertTrue(plan["generation_complete"])
        self.assertEqual(len(plan["variants"]), len(self.fields))


class DatasetQueueCampaignTests(unittest.TestCase):
    setUp = campaign_fixtures.CampaignPendingRecoveryTests.setUp
    run_campaign = campaign_fixtures.CampaignPendingRecoveryTests.run_campaign

    def test_dataset_queue_waits_for_its_unknown_group_before_advancing(self):
        execute = self.batches.execute

        def run(spec, **kwargs):
            try:
                return execute(spec, **kwargs)
            except Exception:
                atomic_write_json(self.batches.active_batch_path / "field_research_plan.json", {
                    "schema_version": 2, "generation_complete": True,
                    "generation_progress": {"next_field_offset": 100, "packet_size": 16},
                })
                raise

        self.batches.execute = run
        result = self.run_campaign()
        self.assertEqual(self.batches.calls, ["U1"], "unknown is not a completed Dataset queue")
        self.assertEqual(result["status"], "unresolved")
        self.assertEqual(result["budget"]["reserved"]["batches"], 1)
        self.assertEqual(self.gateway.unknown, {"U1"})

    def test_model_interruption_before_first_post_retains_original_production_session(self):
        from alpha_research.integrations.model.errors import ModelError
        self.batches.failures.clear()
        execute = self.batches.execute

        def interrupted(spec, **kwargs):
            result = execute(spec, **kwargs)
            atomic_write_json(Path(result["batch_dir"]) / "field_research_plan.json", {
                "schema_version": 2, "generation_complete": False,
                "generation_progress": {"next_field_offset": 16, "packet_size": 16},
            })
            raise ModelError("offline model interruption")

        self.batches.execute = interrupted
        result = self.run_campaign()
        self.assertEqual(result["status"], "unresolved")
        self.assertEqual(result["budget"]["reserved"]["batches"], 1)
        self.assertEqual(result["budget"]["used"]["batches"], 0)
        self.assertEqual(self.batches.calls, ["U1"])
        self.assertEqual(read_json(Path(result["state_path"]))["active_item"], 0)


class DatasetQueuePreparationTests(unittest.TestCase):
    setUp = agent_fixtures.Testbuild_regular_batch_runner.setUp

    def test_missing_catalog_still_blocks_expression_generation_and_simulations(self):
        from alpha_research.integrations.brain.gateway import GatewayError
        original = self.gateway.call
        for missing in ("get_datafields", "get_operators"):
            with self.subTest(missing=missing):
                def call(command, **params):
                    if command == missing:
                        raise GatewayError("offline catalog unavailable", code="CATALOG_UPSTREAM_ERROR")
                    return original(command, **params)
                self.gateway.call = call
                agent = build_regular_batch_runner(self.gateway, self.model, self.config, Path(self.tmp.name))
                with self.assertRaises(GatewayError):
                    agent.execute(BatchSpec("slow lending signal", dataset_id="risk60", field_research=True))
                self.assertNotIn("construct_field_expressions", self.model.tasks)
                self.assertNotIn("simulate_batch", [name for name, _ in self.gateway.calls])

    def test_entire_sampled_pool_is_planned_without_a_second_model_selection(self):
        original = self.gateway.call
        fields = [{"id": f"signal_{i}", "type": "MATRIX", "dataset": {"id": "risk60"},
                   "description": "Observed lender signal", "coverage": 0.9,
                   "dateCoverage": 0.9, "alphaCount": 1} for i in range(120)]
        self.gateway.call = lambda command, **params: fields if command == "get_datafields" else original(command, **params)
        self.model.decisions["plan_probes"]["core_fields"] = ["signal_0"]
        agent = build_regular_batch_runner(self.gateway, self.model, self.config, Path(self.tmp.name))
        agent.field_plans.construct = Mock(return_value={"status": "offline"})
        pool = Path(self.tmp_parent.name) / "pool.json"
        agent.execute(BatchSpec("slow lending signal", dataset_id="risk60",
                               field_research=True, field_pool_path=pool))
        planned = agent.field_plans.construct.call_args.args[2]
        self.assertEqual(len(planned), 100, "the model must not silently shrink the sampled pool")
        self.assertEqual(planned, read_json(pool)["field_ids"])
        self.assertNotIn("plan_probes", self.model.tasks)

    def test_setting_selection_does_not_fetch_unused_field_and_operator_catalogs(self):
        from alpha_research.agents.decisions import DecisionIdentity
        self.config["scope"]["neutralization"] = None
        agent = build_regular_batch_runner(self.gateway, self.model, self.config, Path(self.tmp.name))
        scope = {"region": "GLB", "delay": 1, "universe": "TOP3000"}
        agent.scope_resolver.resolve("slow lending signal", identity=DecisionIdentity.for_research("offline"),
                                     dataset_id="risk60", dataset_scope_proof={
                                         "dataset_id": "risk60", "detail_scope": scope})
        calls = [name for name, _ in self.gateway.calls]
        self.assertNotIn("get_datafields", calls)
        self.assertNotIn("get_operators", calls)
        self.assertIn("select_scope", self.model.tasks)


if __name__ == "__main__":
    unittest.main()
