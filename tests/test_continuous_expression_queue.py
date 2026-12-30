"""Regression contracts for continuous expression queue."""

from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.integrations.brain.common import PlatformError
from tests.campaign_case import CampaignCase


class ContinuousExpressionQueueTests(CampaignCase):
    def test_ten_anchor_packets_resume_and_keep_platform_groups_at_eight_or_less(self):
        from alpha_research.workflows.regular.semantic_field_plan import (
            FIXED_PACKING,
            _entries,
        )
        entries=_entries({"fields":[{"id":str(i)} for i in range(21)]},{},{},None,packing=FIXED_PACKING)
        self.assertEqual([len(row["field_ids"]) for row in entries],[10,10,1])
        self.scenario()
        with self.assertRaises((ValueError,PlatformError)): self.publish(*(f"rank(z)+{i}" for i in range(9)))

    def test_cursor_cannot_skip_fields_without_generation_or_failure_evidence(self):
        self.open_first()
        with self.assertRaises((TaskStorageError,ValueError)):self.schedule.complete(self.grant,self.batch,cursor=-1,report={"generation_complete":True})
        self.assertEqual(self.attempts(),0)

    def test_construct_setup_failure_drains_an_already_started_pipeline(self):
        task,grant=self.start()
        self.assertEqual(self.finish(task,"stopped")["status"],"stopped")
        self.assertEqual(self.occupied(),0)

    def test_start_waits_for_inventory_and_slots_consume_while_model_is_busy(self):
        self.pending_model(lost=False)
        self.assertEqual(self.occupied(),2)


class DatasetQueueCampaignTests(CampaignCase):
    def test_dataset_queue_waits_for_its_unknown_group_before_advancing(self):
        self.blocked()
        with self.assertRaises(TaskStorageError):self.schedule.complete(self.grant,self.batch,cursor=1,report={"generation_complete":True,"generation_outcome":"admitted_families"})

    def test_interrupted_model_keeps_session_and_slots_before_first_post(self):
        ticket = self.pending_model()
        self.assertTrue(ticket["session_id"])
        self.assertEqual(self.occupied(), 2)
        self.assertEqual(self.sql("SELECT count(*) FROM ar.model_call WHERE account_id=%s AND status='UNKNOWN'"), 1)


class DatasetQueuePreparationTests(CampaignCase):
    def test_missing_catalog_still_blocks_expression_generation_and_simulations(self):
        task,grant=self.start()
        with self.assertRaises((ValueError,TaskStorageError,RuntimeError)):self.schedule.freeze_scope(grant)
        self.assertEqual(self.reader.model_totals(task["task_id"])["calls"],0)

    def test_entire_sampled_pool_is_planned_without_a_second_model_selection(self):
        row=self.open_first()
        self.assertTrue(row["pool_id"])
        self.assertEqual(len(self.page()["rows"]), 1)
        self.assertEqual(self.page()["datasets"][0]["expected_visits"], 1)
        self.assertEqual(self.reader.model_totals(self.task["task_id"])["calls"],0)

    def test_setting_selection_does_not_fetch_unused_field_and_operator_catalogs(self):
        from tests.test_postgresql_catalog import SETTINGS
        self.refresh(SETTINGS)
        self.assertTrue(self.client.calls)
        self.assertFalse(any(p in ("/operators","/data-fields") for _,p,_ in self.client.calls))
