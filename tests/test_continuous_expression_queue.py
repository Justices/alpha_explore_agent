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
        self.context = replace(self.context, field_research=True,
                               fields_json=json.dumps(list(self.rows.values())),
                               operators=("rank", "ts_mean"))
        BatchRepository(self.batch).capture_inputs(self.context)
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
        self.addCleanup(patch.stopall)
        patch("alpha_research.workflows.regular.field_plan.platform_settings",
              return_value=self.settings).start()

    def proposal(self, fields):
        research = {key: "Observed signal with a falsifiable economic hypothesis" for key in (
            "idea", "data_rationale", "operator_rationale", "field_relationship",
            "settings_rationale", "expected_behavior", "failure_criterion")}
        return [{"field_id": field, "expression": f"rank({field})",
                 "reason": "Compare observed levels", "research": research} for field in fields]

    def test_resume_finishes_the_original_pool_without_changing_published_groups(self):
        variants = self.proposal(self.fields[:16])
        catalog = {field: {"type": "MATRIX", "dataset": "analyst10"} for field in self.fields}
        validation = {v["expression"]: validate(v["expression"], "analyst10", catalog, {"rank"},
                                               operator_definitions=[]) for v in variants}
        with patch.object(self.pipeline.dispatcher, "publish"):
            self.pipeline.producer.publish(target_fields=self.fields, variants=variants,
                                           validation=validation, failures=[])
        path = self.pipeline.producer.repository.plan_path
        plan = read_json(path)
        plan["generation_progress"] = {"next_field_offset": 16, "packet_size": 16}
        atomic_write_json(path, plan)
        original = {entry["ref"]: (self.batch / entry["ref"]).read_bytes() for entry in plan["groups"]}
        pipeline = self.factory.create(self.batch, self.context)
        consumed = []
        pipeline.dispatcher.enqueue = lambda entry: consumed.append(entry["group"])
        pipeline.dispatcher.collect = Mock()
        pipeline.recovery.recover_and_qualify = Mock(return_value={
            "field_research_status": "complete", "child_batches": [],
            "execution_failures": [], "alpha_ids": [],
        })
        self.agent.case_evidence.read_case.return_value = {}

        def decide(task, request, **kwargs):
            rows = [{"field_id": row["field_id"], "variants": [row]}
                    for row in self.proposal(request["target_field_ids"])]
            return SimpleNamespace(decision={"fields": rows}, identity=SimpleNamespace(session_id="offline"),
                                   call_id="resume")

        self.decisions.decide.side_effect = decide
        with patch.object(self.factory, "create", return_value=pipeline):
            self.service.execute(self.batch, self.context, resume_published=True)
        from alpha_research.workflows.regular.field_pipeline.common import MODEL_FIELD_PACKET_SIZE
        expected_packets = [self.fields[i:i + MODEL_FIELD_PACKET_SIZE]
                            for i in range(16, len(self.fields), MODEL_FIELD_PACKET_SIZE)]
        self.assertEqual([call.args[1]["target_field_ids"] for call in self.decisions.decide.call_args_list],
                         expected_packets, "resume must generate only the unvisited fields")
        self.assertEqual(consumed, [1, 2, 3, 4, 5, 6])
        saved = read_json(path)
        self.assertTrue(saved["generation_complete"])
        self.assertEqual(len(saved["variants"]), 48)
        for ref, data in original.items():
            self.assertEqual((self.batch / ref).read_bytes(), data)
        self.agent.gateway.call.assert_not_called()

    def test_resume_input_failure_cannot_leave_a_dispatcher_running(self):
        variants = self.proposal(self.fields[:32])
        catalog = {f: {"type": "MATRIX", "dataset": "analyst10"} for f in self.fields}
        validation = {v["expression"]: validate(v["expression"], "analyst10", catalog, {"rank"},
                                               operator_definitions=[]) for v in variants}
        with patch.object(self.pipeline.dispatcher, "publish"):
            self.pipeline.producer.publish(target_fields=self.fields, variants=variants,
                                           validation=validation, failures=[])
        path = self.pipeline.producer.repository.plan_path
        plan = read_json(path)
        plan["generation_progress"] = {"next_field_offset": 32, "packet_size": 16}
        atomic_write_json(path, plan)
        pipeline = self.factory.create(self.batch, self.context)
        pipeline.dispatcher.enqueue = Mock()
        pipeline.dispatcher.collect = Mock()
        self.agent.case_evidence.read_case.side_effect = OSError("unreadable case evidence")
        try:
            with patch.object(self.factory, "create", return_value=pipeline):
                with self.assertRaisesRegex(OSError, "unreadable case evidence"):
                    self.service.execute(self.batch, self.context, resume_published=True)
            consumer = pipeline.dispatcher._consumer
            self.assertFalse(consumer and consumer.is_alive(), "failed resume must relinquish dispatch ownership")
            pipeline.dispatcher.enqueue.assert_not_called()
        finally:
            pipeline.dispatcher.drain()

    def test_cursor_cannot_skip_fields_without_generation_or_failure_evidence(self):
        from alpha_research.workflows.regular.errors import BatchRecoveryRequired
        variants = self.proposal(self.fields[:16])
        catalog = {f: {"type": "MATRIX", "dataset": "analyst10"} for f in self.fields}
        validation = {v["expression"]: validate(v["expression"], "analyst10", catalog, {"rank"},
                                               operator_definitions=[]) for v in variants}
        with patch.object(self.pipeline.dispatcher, "publish"):
            self.pipeline.producer.publish(target_fields=self.fields, variants=variants,
                                           validation=validation, failures=[])
        path = self.pipeline.producer.repository.plan_path
        plan = read_json(path)
        plan["generation_progress"] = {"next_field_offset": 48, "packet_size": 16}
        atomic_write_json(path, plan)
        self.agent.case_evidence.read_case.return_value = {}
        self.pipeline.dispatcher.enqueue = Mock()
        self.pipeline.dispatcher.collect = Mock()
        self.pipeline.recovery.recover_and_qualify = Mock(return_value={
            "field_research_status": "complete", "child_batches": [],
            "execution_failures": [], "alpha_ids": [],
        })
        with patch.object(self.factory, "create", return_value=self.pipeline):
            with self.assertRaisesRegex(BatchRecoveryRequired, "generation cursor"):
                self.service.execute(self.batch, self.context, resume_published=True)
        self.decisions.decide.assert_not_called()
        self.pipeline.dispatcher.enqueue.assert_not_called()
        self.assertFalse(read_json(path)["generation_complete"])

    def test_construct_setup_failure_drains_an_already_started_pipeline(self):
        variants = self.proposal(self.fields[:32])
        self.pipeline.dispatcher.enqueue = Mock()
        self.pipeline.dispatcher.collect = Mock()
        self.pipeline.producer.publish(
            target_fields=self.fields, variants=variants,
            validation={row["expression"]: {"verdict": "PASS"} for row in variants}, failures=[],
        )
        with self.assertRaises(AttributeError):
            self.service.construct(self.batch, self.context, self.fields, self.rows, {},
                                   {"rank"}, [], None, _pipeline=self.pipeline)
        self.assertFalse(self.pipeline.dispatcher._consumer.is_alive())
        self.decisions.decide.assert_not_called()

    def test_start_waits_for_inventory_and_slots_consume_while_model_is_busy(self):
        model_busy, release_model, consumed_inventory = Event(), Event(), Event()
        calls, consumed, errors = [], [], []
        from alpha_research.workflows.regular.field_pipeline.common import MODEL_FIELD_PACKET_SIZE, GROUP_SIZE
        prefill_calls = (self.pipeline.dispatcher.prefill_groups * GROUP_SIZE + MODEL_FIELD_PACKET_SIZE - 1) // MODEL_FIELD_PACKET_SIZE
        busy_call = prefill_calls + 1
        self.addCleanup(release_model.set)

        def decide(task, request, **kwargs):
            calls.append(request)
            if len(calls) == busy_call:
                model_busy.set()
                if not release_model.wait(5):
                    raise RuntimeError("test model release timed out")
                self.stop.touch()
            research = {key: "Observed signal with a falsifiable economic hypothesis" for key in (
                "idea", "data_rationale", "operator_rationale", "field_relationship",
                "settings_rationale", "expected_behavior", "failure_criterion")}
            return SimpleNamespace(decision={"fields": [{"field_id": field, "variants": [{
                "expression": f"rank(ts_mean({field}, {len(calls) + 2}))", "reason": "Smooth observed signal",
                "research": research}]} for field in request["target_field_ids"]]},
                identity=SimpleNamespace(session_id="offline"), call_id=str(len(calls)))

        def consume(entry):
            plan = read_json(self.pipeline.producer.repository.plan_path)
            self.assertGreaterEqual(len(plan["groups"]), 4, "preload two waves for two slots")
            self.pipeline.producer.repository.load_group(entry)
            consumed.append(entry["group"])
            if len(consumed) >= 4:
                consumed_inventory.set()

        self.decisions.decide.side_effect = decide
        self.pipeline.dispatcher.enqueue = consume
        self.pipeline.dispatcher.collect = Mock()
        self.pipeline.recovery.recover_and_qualify = Mock(return_value={
            "field_research_status": "user_stopped", "child_batches": [],
            "execution_failures": [], "alpha_ids": [],
        })
        self.agent.simulation.coordinator.budget = None

        def run():
            try:
                self.service.construct(
                    self.batch, self.context, self.fields, self.rows,
                    {field: {"type": "MATRIX", "dataset": "analyst10"} for field in self.fields},
                    {"rank", "ts_mean"}, [], {},
                )
            except BaseException as exc:
                errors.append(exc)

        with patch.object(self.factory, "create", return_value=self.pipeline):
            worker = Thread(target=run)
            worker.start()
            try:
                self.assertTrue(model_busy.wait(5), "producer must keep preparing the fixed pool without draining")
                self.assertTrue(consumed_inventory.wait(5), "slots must use inventory during model latency")
                self.assertEqual(len(calls), busy_call)
                self.assertFalse(set(calls[0]["target_field_ids"]) & set(calls[1]["target_field_ids"]))
                self.assertTrue(calls[1]["prior_expressions"])
            finally:
                release_model.set()
                worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], ResearchError)
        plan = read_json(self.pipeline.producer.repository.plan_path)
        self.assertFalse(plan["generation_complete"])
        self.assertEqual(plan["target_field_ids"], self.fields)
        self.assertEqual(consumed[:4], [1, 2, 3, 4])
        self.agent.gateway.call.assert_not_called()  # no catalog or setting discovery between waves

    def test_full_inventory_pauses_model_calls_until_consumer_takes_work(self):
        consuming, release, next_call = Event(), Event(), Event()
        errors, calls = [], []
        from alpha_research.workflows.regular.field_pipeline.common import MODEL_FIELD_PACKET_SIZE, GROUP_SIZE
        prefill_calls = (self.pipeline.dispatcher.prefill_groups * GROUP_SIZE + MODEL_FIELD_PACKET_SIZE - 1) // MODEL_FIELD_PACKET_SIZE

        def decide(task, request, **kwargs):
            calls.append(request)
            if len(calls) == prefill_calls + 1:
                next_call.set()
            return SimpleNamespace(decision={"fields": [
                {"field_id": row["field_id"], "variants": [row]}
                for row in self.proposal(request["target_field_ids"])]},
                identity=SimpleNamespace(session_id="offline"), call_id=str(len(calls)))

        def consume(entry):
            consuming.set()
            if not release.wait(5):
                raise RuntimeError("test consumer release timed out")

        self.decisions.decide.side_effect = decide
        self.pipeline.dispatcher.enqueue = consume
        self.pipeline.dispatcher.collect = Mock()
        self.pipeline.recovery.recover_and_qualify = Mock(return_value={
            "field_research_status": "complete", "child_batches": [],
            "execution_failures": [], "alpha_ids": [],
        })

        def run():
            try:
                self.service.construct(self.batch, self.context, self.fields, self.rows,
                    {f: {"type": "MATRIX", "dataset": "analyst10"} for f in self.fields},
                    {"rank", "ts_mean"}, [], {})
            except BaseException as exc:
                errors.append(exc)

        with patch.object(self.factory, "create", return_value=self.pipeline):
            worker = Thread(target=run)
            worker.start()
            try:
                self.assertTrue(consuming.wait(5))
                self.assertFalse(next_call.wait(0.2), "full inventory must not spend another model call")
            finally:
                release.set()
                worker.join(5)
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
