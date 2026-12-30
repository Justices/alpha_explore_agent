"""Regression contracts for current research contract."""


import copy
from dataclasses import replace

from alpha_research.domain.research_contract import (
    RESEARCH_CONTRACT_VERSION,
    IncompatibleResearchTaskError,
    current_research_contract,
    require_current_research_contract,
)
from alpha_research.domain.task_execution import current_revision
from tests.campaign_case import CampaignCase


class CurrentResearchContractTests(CampaignCase):
    def test_current_is_exact_and_legacy_records_are_not_rewritten(self):
        self.assertEqual(self.admin.execute("SELECT ar.executable_contract()").fetchone()[0], RESEARCH_CONTRACT_VERSION)
        current = {"research_contract_version": RESEARCH_CONTRACT_VERSION}
        self.assertTrue(current_research_contract(current))
        require_current_research_contract(current)
        for record in ({}, {"research_contract_version": 2}, {"research_contract_version": 3}, {"research_contract_version": 4},
                       {"research_contract_version": 5}, {"research_contract_version": str(RESEARCH_CONTRACT_VERSION)},
                       {"research_contract_version": True}):
            before = copy.deepcopy(record)
            with self.assertRaisesRegex(IncompatibleResearchTaskError, "RESEARCH_CONTRACT_INCOMPATIBLE"):
                require_current_research_contract(record)
            self.assertEqual(record, before)

    def test_old_task_resume_cannot_access_launch_or_allocator(self):
        self.stale(contract_version=1)

    def test_old_field_plan_cannot_start_a_pipeline(self):
        self.plan()
        with self.assertRaises(IncompatibleResearchTaskError):
            self.schedule.reserve(replace(self.grant,contract_version=2),batch_id="legacy")

    def test_historical_batch_serialization_is_not_promoted_to_current(self):
        task=self.register()
        with self.assertRaises(IncompatibleResearchTaskError):
            current_revision({k:v for k,v in task.items() if k!="contract_version"})
        self.assertEqual(self.reader.inspect(task["task_id"])["revision"],task["revision"])
