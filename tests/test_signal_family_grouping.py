"""Offline unit coverage for family-aware microbatch publication."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from alpha_research.workflows.regular.errors import BatchRecoveryRequired
from alpha_research.workflows.regular.field_pipeline.common import (
    FAMILY_GROUP_POLICY, pack_signal_families,
)
from alpha_research.workflows.regular.field_pipeline.producer import ExpressionProducer
from alpha_research.workflows.regular.field_pipeline.groups import ExpressionGroupRepository
from alpha_research.state.store import read_json
from alpha_research.workflows.regular.field_pipeline.recovery import FieldGroupRecovery


def family(name, standalone=False):
    stages = ("signal",) if standalone else ("baseline", "mechanism", "control")
    return [{"expression": name + "_" + stage, "field_id": name,
             "comparison": {"relationship_id": name, "stage": stage}}
            for stage in stages]


class SignalFamilyGroupingTests(unittest.TestCase):
    def test_three_comparisons_do_not_split_at_eight(self):
        variants = family("a") + family("b") + family("c")
        groups = pack_signal_families(variants)
        self.assertEqual([len(group) for group in groups], [6, 3])
        self.assertEqual([item for group in groups for item in group], variants)

    def test_finite_budget_groups_keep_each_family_independent(self):
        variants = family("a") + family("b", True) + family("c")
        groups = pack_signal_families(variants, single_family=True)
        self.assertEqual([len(group) for group in groups], [3, 1, 3])
        self.assertEqual([item for group in groups for item in group], variants)

    def test_standalone_and_tail(self):
        self.assertEqual(pack_signal_families(family("a", True)), [family("a", True)])
        self.assertEqual(pack_signal_families([]), [])

    def test_multiple_signals_have_a_verified_whole_family_boundary(self):
        from copy import deepcopy
        signals = []
        for i in range(1, 4):
            item = family("s", True)[0]
            item["expression"] = "signal_" + str(i)
            item["comparison"].update(signal_index=i, signal_count=3, parent_expression=None,
                                      structure_fingerprint=str(i)*64)
            signals.append(item)
        groups = pack_signal_families(family("a") + family("b") + signals)
        self.assertEqual([len(g) for g in groups], [6, 3])
        self.assertEqual(groups[-1], signals)
        for change in ({"signal_index": 1}, {"signal_count": 2}, {"parent_expression": "signal_1"},
                       {"structure_fingerprint": "1" * 64}, {"signal_index": True}):
            invalid = deepcopy(signals)
            invalid[1]["comparison"].update(change)
            with self.subTest(change=change), self.assertRaises(BatchRecoveryRequired):
                pack_signal_families(invalid)
        with self.assertRaises(BatchRecoveryRequired):
            pack_signal_families(signals[:-1])
        with self.assertRaises(BatchRecoveryRequired):
            pack_signal_families(signals, capacity=2)

    def test_incomplete_or_repeated_family_is_rejected(self):
        for variants in (family("a")[:2], family("a", True) * 2,
                         family("a") + family("b")[1:]):
            with self.subTest(variants=variants), self.assertRaises(BatchRecoveryRequired):
                pack_signal_families(variants)

    def test_first_packet_published_before_final(self):
        with TemporaryDirectory() as directory:
            # ExpressionGroupRepository and BatchContext resolve their roots.
            batch = Path(directory).resolve()
            repository = SimpleNamespace(batch=batch, plan_path=batch / "plan.json",
                context=SimpleNamespace(field_research_version=3, scope={}, dataset_id="sample"))
            dispatcher = Mock(deferred=True, slots=8, queued_count=0)
            dispatcher.stopped.return_value = False
            dispatcher.remaining_budget.return_value = None
            producer = ExpressionProducer(repository=repository, dispatcher=dispatcher)
            variants = family("a")
            validation = {item["expression"]: {"verdict": "PASS"} for item in variants}
            with patch("alpha_research.workflows.regular.field_pipeline.producer.platform_settings", return_value={}):
                producer.publish(target_fields=["a"], variants=variants, validation=validation, failures=[])
                manifest = read_json(repository.plan_path)
                self.assertEqual(manifest["variant_count"], 3)
                self.assertNotIn("variants", manifest)
                self.assertNotIn("validation", manifest)
                # Exercise the real reconstruction without creating an unrelated
                # production BatchContext or touching a platform.
                loader = object.__new__(ExpressionGroupRepository)
                loader.batch = batch
                loader.context = repository.context
                loader.plan_path = repository.plan_path
                with patch("alpha_research.workflows.regular.field_pipeline.groups.platform_settings", return_value={}):
                    materialized = loader.load_plan()
                    self.assertEqual(materialized["variants"], variants)
                    self.assertEqual(materialized["validation"], validation)
                producer.publish(target_fields=["a"], variants=variants, validation=validation, failures=[], final=True)
                self.assertEqual(read_json(repository.plan_path)["variants"], variants)
            first, last = dispatcher.publish.call_args_list
            self.assertEqual(first.args[0][0]["size"], 3)
            self.assertFalse(first.kwargs["final"])
            self.assertEqual(last.args[0], [])
            self.assertTrue(last.kwargs["final"])
            self.assertEqual(producer.group_policy, FAMILY_GROUP_POLICY)

    def test_symlinked_execution_plan_directory_remains_rejected(self):
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            batch = root / "batch"
            batch.mkdir()
            outside = root / "outside"
            outside.mkdir()
            try:
                (batch / "execution_plans").symlink_to(outside, target_is_directory=True)
            except (OSError, NotImplementedError) as exc:
                self.skipTest(f"directory symlink unavailable: {type(exc).__name__}")
            repository = SimpleNamespace(batch=batch, plan_path=batch / "plan.json",
                context=SimpleNamespace(field_research_version=3, scope={}, dataset_id="sample"))
            dispatcher = Mock(deferred=True, slots=8, queued_count=0)
            dispatcher.stopped.return_value = False
            dispatcher.remaining_budget.return_value = None
            producer = ExpressionProducer(repository=repository, dispatcher=dispatcher)
            variants = family("a")
            validation = {item["expression"]: {"verdict": "PASS"} for item in variants}
            with patch("alpha_research.workflows.regular.field_pipeline.producer.platform_settings", return_value={}):
                with self.assertRaisesRegex(BatchRecoveryRequired, "path is symlinked"):
                    producer.publish(target_fields=["a"], variants=variants, validation=validation, failures=[])
            dispatcher.publish.assert_not_called()
            self.assertFalse(repository.plan_path.exists())
            self.assertEqual(list(outside.iterdir()), [])



class IncrementalQualificationTests(unittest.TestCase):
    def test_only_ready_prefix_qualifies_in_order_and_not_twice(self):
        repository = Mock()
        repository.child.side_effect = lambda number: Path(str(number))
        dispatcher = Mock(deferred=True)
        dispatcher.stopped.return_value = False
        dispatcher.ready_readbacks.return_value = {Path("2")}
        dispatcher.budget_skipped.return_value = frozenset()
        service = FieldGroupRecovery(repository=repository, dispatcher=dispatcher,
            recovery=Mock(), case_evidence=Mock(), batches=Mock())
        entries = [{"group": 1}, {"group": 2}]
        with patch.object(service, "_qualify_child", return_value={"alpha_ids": []}) as qualify:
            service.qualify_ready_prefix(entries)
            qualify.assert_not_called()
            dispatcher.ready_readbacks.return_value = {Path("1"), Path("2")}
            service.qualify_ready_prefix(entries)
            service.qualify_ready_prefix(entries)
            self.assertEqual([call.args[0]["group"] for call in qualify.call_args_list], [1, 2])
            self.assertTrue(all(call.kwargs["attribute"] for call in qualify.call_args_list))


    def test_budget_skipped_prefix_does_not_block_readback(self):
        repository = Mock()
        repository.child.side_effect = lambda number: Path(str(number))
        dispatcher = Mock(deferred=True)
        dispatcher.stopped.return_value = False
        dispatcher.ready_readbacks.return_value = {Path("2")}
        dispatcher.budget_skipped.return_value = {Path("1")}
        service = FieldGroupRecovery(repository=repository, dispatcher=dispatcher,
            recovery=Mock(), case_evidence=Mock(), batches=Mock())
        with patch.object(service, "_qualify_child", return_value={"alpha_ids": []}) as qualify:
            service.qualify_ready_prefix([{"group": 1}, {"group": 2}])
            qualify.assert_called_once_with({"group": 2}, Path("2"), attribute=True)
