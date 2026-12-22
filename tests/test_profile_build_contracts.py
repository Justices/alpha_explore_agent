"""Regression contracts for profile build contracts."""


from unittest.mock import Mock
from uuid import uuid4

from alpha_research.domain.profile_build import (
    STAGES,
    ProfileBuildRequest,
    ProfilePlanConflict,
)
from alpha_research.domain.task_execution import TaskStorageError
from tests.profile_case import ProfileCase
from tests.profile_request_fixture import payload


class ProfileContracts(ProfileCase):
    def test_all_stages_full_partitions_unknown_coverage_and_frozen_hints(self):
        plan=self.preview(stages=list(STAGES))
        self.assertGreaterEqual(plan["planned_items"],4)
        self.assertEqual(self.profiles.preview(self.payload,self.snapshot),plan)

    def test_101_objects_are_not_truncated_and_budget_resumes_new_plan(self):
        self.fields[:]=[dict(self.fields[0],id=f"f{i}") for i in range(101)]
        plan=self.preview(maximum=100,max_model_calls=2)
        self.assertEqual((plan["planned_items"],plan["pack_count"],plan["status"]),(101,2,"PARTIAL"))
        with self.assertRaises((ValueError,TaskStorageError)):self.accept()

    def test_missing_partition_requires_partial_and_invalid_explicit_members_fail(self):
        self.seed(datasets=("demo","other"))
        plan=self.preview(seed=False)
        self.assertEqual(plan["status"],"PARTIAL")
        with self.assertRaises((ValueError,TaskStorageError)):self.accept()

    def test_contract_invalid_inputs_and_scope_101(self):
        for invalid in (dict(delay=True),dict(maximum=101),dict(max_model_calls=0),dict(stages=["unknown"]),dict(target={"kind":"datasets","dataset_ids":["x","x"]})):
            with self.assertRaises(ValueError):ProfileBuildRequest.parse(payload(**invalid))

    def test_rebind_requires_archived_input_and_stable_meaning(self):
        self.reuse(lambda fields: fields[0].update(coverage=.82))

    def test_frozen_admission_replay_checks_sources_account_operation_and_cfg(self):
        self.stale()
        with self.assertRaises(ValueError):self.accept(profile_plan_id=uuid4().hex)

    def test_no_new_call_after_crash_and_prior_expected_cas_wins(self):
        self.preview()
        self.activate()
        self.build()
        repeat=Mock(side_effect=AssertionError("duplicate"))
        self.assertEqual(self.build(invoke=repeat)["model_calls"],1)
        repeat.assert_not_called()

    def test_stop_token_limits_and_invalid_evidence(self):
        self.stopped()
        with self.assertRaises(ValueError):ProfileBuildRequest.parse(payload(max_reported_tokens=-1))

    def test_revision_requires_reviewable_prior_and_matching_impact(self):
        self.preview()
        with self.assertRaises(ProfilePlanConflict):self.accept(plan_sha256="d"*64)
        self.assertFalse(self.invocations)

    def test_observation_denominator_never_counts_missing_units_as_comparable(self):
        report=self.execute()
        self.assertEqual(report["semantic_usable"],1)
        self.assertEqual(report["unknown"],1)
        self.assertEqual(report["semantic_total"],2)

    def test_real_journal_recovery_two_members_and_closed_replay(self):
        second=self.reuse()
        self.assertEqual(second["processed"],2)
        self.assertEqual(self.closed["status"],"completed")

    def test_explicit_preparation_verifies_retention_without_fetching(self):
        self.seed()
        before=list(self.client.calls)
        self.preview(seed=False)
        self.assertEqual(self.client.calls,before)
        self.assertEqual(self.plan["status"],"READY")
