"""Regression contracts for state filesystem."""


import unittest

from tests.postgresql_instance import offline_checkpoints, regression_cluster


class LocalFileSystemSafetyTests(unittest.TestCase):
    def test_regular_path_without_symlink_ancestors_is_safe(self):
        with offline_checkpoints(*regression_cluster()) as journal:
            row={"mode":"offline_mock","request":{"research_id":"nested/a"}}
            journal.save(row)
            self.assertEqual(journal.read("nested/a"),row)
            self.assertIsNone(journal.read("a"))

    def test_symlink_in_any_ancestor_makes_path_unsafe(self):
        with offline_checkpoints(*regression_cluster()) as writer, offline_checkpoints(*regression_cluster()) as other:
            row={"mode":"offline_mock","request":{"research_id":"sibling"}}
            writer.save(row)
            self.assertIsNone(other.read("sibling"))
            self.assertIsNone(other.read("../sibling"))
