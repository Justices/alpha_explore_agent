"""Committed publication and model evidence are replayed without another provider or reservation."""

from unittest.mock import Mock, patch
from uuid import uuid4

from alpha_research.agents.model_contracts import ProviderResponse
from alpha_research.application.database_model import ModelDelivery
from alpha_research.domain.task_execution import ExecutionGrant, TaskStorageError
from alpha_research.state.postgresql.model_calls import ModelDecisionStore
from alpha_research.state.postgresql.profiles import ProfileStore
from tests.profile_case import ProfileCase


def direction(name):
    return dict(id=name, name="revision", mechanism="earnings", hypothesis="underreaction",
                falsification="no continuation", methods=["rank"],
                field_roles=[dict(role="signal", information_type="estimate", candidate_fields=["z"])])


class DiscoveryContracts(ProfileCase):
    def setUp(self):
        super().setUp()
        self.seed()

    def admit(self, *, patterns=True):
        request = dict(self.scope, dataset_id="demo", workflow="research_cognition", allow_model_call=True,
                       operation_id=uuid4().hex, include_signal_patterns=patterns, maximum=50,
                       lead="codex", executor="codex")
        task = self.profiles.discover(request, self.snapshot, self.workspace)
        self.running = self.writer.prepare(self.claim(task), self.lease, process_id=101)
        self.grant = ExecutionGrant.from_session(self.running, self.lease)
        self.auth = self.writer.inputs(self.grant)["request"]

    def close(self):
        return self.writer.close(self.running, self.lease, receipt=self.receipt(self.running))

    def run_directions(self, names):
        result = dict(directions=[direction(name) for name in names], limitations=[])
        provider = Mock(return_value=ProviderResponse.create(result, usage={"input_tokens": 4, "output_tokens": 2}))
        outcome = self.build(invoke=provider)
        self.assertEqual(provider.call_count, 1)
        return outcome

    def test_partial_report_does_not_run_patterns_and_is_not_published_twice(self):
        self.admit(patterns=False)
        self.assertEqual(self.run_directions(["a"])["publication_outcome"], "COMPLETE")
        self.assertEqual(self.close()["status"], "completed")
        self.admit()
        outcome = self.run_directions(["a", "b"])
        self.assertEqual(outcome["publication_outcome"], "PARTIAL")
        self.assertFalse(outcome["dependency_ready"])
        self.assertEqual((outcome["usable"], outcome["conflicts"]), (1, 1))
        report, = outcome["receipts"]
        self.assertEqual(report["status"], "PUBLISHED")
        self.assertEqual([r["status"] for r in report["publications"]], ["CONFLICT", "PUBLISHED"])
        self.assertEqual([r["position"] for r in report["publications"]], [1, 2])
        with patch.object(ModelDecisionStore, "reserve", side_effect=AssertionError("extra reservation")), \
                patch.object(ProfileStore, "step", side_effect=AssertionError("write during readback")), \
                patch.object(ProfileStore, "commit", side_effect=AssertionError("extra publication")):
            self.assertEqual(self.build(invoke=Mock(side_effect=AssertionError("provider"))), outcome)
        self.assertEqual(self.close()["status"], "partial")
        self.assertEqual(self.sql("SELECT count(*) FROM ar.model_call WHERE account_id=%s"), 2)
        self.assertEqual(self.sql("SELECT count(*) FROM ar.data_profile WHERE account_id=%s AND kind='research_direction'"), 2)

    def test_empty_proposals_and_all_conflicts_have_distinct_task_outcomes(self):
        self.admit(patterns=False)
        self.assertEqual(self.run_directions([])["publication_outcome"], "NO_PROPOSALS")
        self.assertEqual(self.close()["status"], "completed")
        self.admit(patterns=False)
        self.run_directions(["a"])
        self.close()
        self.admit()
        self.assertEqual(self.run_directions(["a"])["publication_outcome"], "CONFLICT")
        self.assertEqual(self.close()["status"], "blocked")

    def test_lost_acknowledgements_after_proposal_and_publication_keep_original_decision(self):
        self.admit(patterns=False)
        commit = ProfileStore.commit
        with patch.object(ProfileStore, "commit", side_effect=TaskStorageError("DATABASE_UNAVAILABLE")):
            with self.assertRaises(TaskStorageError):
                self.run_directions(["a"])
        self.assertEqual(self.sql("SELECT count(*) FROM ar.research_evidence WHERE account_id=%s AND kind='discovery_basis'"), 1)
        self.assertEqual(self.sql("SELECT count(*) FROM ar.data_profile WHERE account_id=%s"), 0)

        def lost(*args, **kwargs):
            commit(*args, **kwargs)
            raise TaskStorageError("DATABASE_UNAVAILABLE")

        provider = Mock(side_effect=AssertionError("provider on replay"))
        with patch.object(ModelDecisionStore, "reserve", side_effect=AssertionError("reservation on replay")):
            with patch.object(ProfileStore, "commit", lost), self.assertRaises(TaskStorageError):
                self.build(invoke=provider)
            result = self.build(invoke=provider)
        self.assertEqual(result["publication_outcome"], "COMPLETE")
        self.assertEqual(self.close()["status"], "completed")
        self.assertEqual(self.sql("SELECT count(*) FROM ar.model_call WHERE account_id=%s"), 1)
        self.assertEqual(self.sql("SELECT count(*) FROM ar.data_profile WHERE account_id=%s"), 2)
        provider.assert_not_called()

    def test_profile_stop_after_reservation_has_local_evidence_and_no_fabricated_usage(self):
        self.admit(patterns=False)
        provider = Mock(side_effect=AssertionError("provider construction"))
        with self.assertRaises(TaskStorageError):
            self.build(invoke=ModelDelivery(lambda: True, provider))
        provider.assert_not_called()
        totals = self.reader.model_totals(self.running["task_id"])
        self.assertEqual((totals["calls"], totals["failed"], totals["unknown"], totals["incomplete_usage"]),
                         (1, 1, 0, 1))
        self.assertEqual(self.sql("SELECT error_code FROM ar.model_call WHERE account_id=%s"), "NOT_DISPATCHED")
        self.assertIsNone(totals["reported_input"])
        self.assertIsNone(totals["reported_output"])
        with self.assertRaises(TaskStorageError):
            self.build(invoke=provider)
        provider.assert_not_called()
