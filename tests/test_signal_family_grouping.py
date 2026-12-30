"""Regression contracts for signal family grouping."""

from unittest import TestCase

from alpha_research.errors import BatchRecoveryRequired
from alpha_research.workflows.regular.signal_families import selection_units
from tests.campaign_case import CampaignCase


def family(name, standalone=False):
    stages = ("signal",) if standalone else ("baseline", "mechanism", "control")
    return [
        {
            "expression": name + "_" + stage,
            "field_id": name,
            "comparison": {"relationship_id": name, "stage": stage},
        }
        for stage in stages
    ]


class SignalFamilyGroupingTests(CampaignCase):


    def test_first_packet_published_before_final(self):
        self.additional_groups = {"last": "rank(z)"}
        self.scenario()
        first = self.publish("z")
        self.assertEqual(first["status"], "PUBLISHED")
        self.assertEqual(self.queue()["published_groups"], 1)
        self.publish("rank(z)", key="last")
        self.assertEqual(self.queue()["published_groups"], 2)


class IncrementalQualificationTests(CampaignCase):
    def test_budget_skipped_prefix_does_not_block_readback(self):
        self.additional_groups = {"skipped": "z"}
        self.scenario(budget=1)
        self.groups.submit(self.grant, self.stage())
        self.assertIsNone(self.stage("z", key="skipped")["charged_at"])
        self.complete()
        self.assertEqual(self.again()["status"], "READ_BACK")


class SignalSelectionTests(TestCase):
    def test_review_units_keep_controls_together_and_independent_signals_separate(self):
        variants = family("a") + family("b", True) + family("c")
        groups = list(selection_units(variants))
        self.assertEqual([len(group) for group in groups], [3, 1, 3])
        self.assertEqual([item for group in groups for item in group], variants)
        self.assertEqual(list(selection_units([])), [])

    def test_multiple_signals_have_a_verified_whole_family_boundary(self):
        from copy import deepcopy

        signals = []
        for i in range(1, 4):
            item = family("s", True)[0]
            item["expression"] = "signal_" + str(i)
            item["comparison"].update(
                signal_index=i, signal_count=3, parent_expression=None, structure_fingerprint=str(i) * 64
            )
            signals.append(item)
        groups = list(selection_units(family("a") + family("b") + signals))
        self.assertEqual([len(g) for g in groups], [3, 3, 1, 1, 1])
        self.assertEqual([g[0] for g in groups[2:]], signals)
        for change in (
            {"signal_index": 1},
            {"signal_count": 2},
            {"parent_expression": "signal_1"},
            {"structure_fingerprint": "1" * 64},
            {"signal_index": True},
        ):
            invalid = deepcopy(signals)
            invalid[1]["comparison"].update(change)
            with self.subTest(change=change), self.assertRaises(BatchRecoveryRequired):
                list(selection_units(invalid))
        with self.assertRaises(BatchRecoveryRequired):
            list(selection_units(signals[:-1]))

    def test_incomplete_or_repeated_family_is_rejected(self):
        for variants in (family("a")[:2], family("a", True) * 2, family("a") + family("b")[1:]):
            with self.subTest(variants=variants), self.assertRaises(BatchRecoveryRequired):
                list(selection_units(variants))
