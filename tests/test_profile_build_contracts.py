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
        self.snapshot["config"]["model_governance"].update(max_calls=1, max_reported_tokens=1,
                                                            enforce_reported_token_limit=True)
        plan=self.preview(maximum=100,max_model_calls=2)
        self.assertEqual(plan["effective_budget"], {"max_model_calls": 2, "max_reported_tokens": 50000})
        self.assertEqual((plan["planned_items"],plan["pack_count"],plan["status"]),(101,2,"PARTIAL"))
        with self.assertRaises((ValueError,TaskStorageError)):self.accept()

    def test_missing_partition_requires_partial_and_invalid_explicit_members_fail(self):
        self.seed(datasets=("demo","other"))
        plan=self.preview(seed=False)
        self.assertEqual(plan["status"],"PARTIAL")
        with self.assertRaises((ValueError,TaskStorageError)):self.accept()

    def test_invalid_profile_requests_are_rejected(self):
        for invalid in (
            dict(delay=True),
            dict(maximum=101),
            dict(max_model_calls=0),
            dict(max_reported_tokens=-1),
            dict(stages=["unknown"]),
            dict(target={"kind": "datasets", "dataset_ids": ["x", "x"]}),
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                ProfileBuildRequest.parse(payload(**invalid))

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

    def test_wrong_plan_digest_is_rejected_before_admission(self):
        self.preview()
        self.assertEqual(self.plan["planned_items"], 2)
        with self.assertRaises(ProfilePlanConflict):
            self.accept(plan_sha256="d" * 64)
        self.assertFalse(self.invocations)

    def test_profile_report_preserves_plan_and_counts_unknown_members(self):
        report = self.execute()
        self.assertEqual(report["plan_sha256"], self.plan["plan_sha256"])
        self.assertEqual(report["semantic_total"], 2)
        self.assertEqual(report["semantic_usable"], 1)
        self.assertEqual(report["unknown"], 1)

    def test_explicit_preparation_verifies_retention_without_fetching(self):
        self.seed()
        before=list(self.client.calls)
        self.preview(seed=False)
        self.assertEqual(self.client.calls,before)
        self.assertEqual(self.plan["status"],"READY")
