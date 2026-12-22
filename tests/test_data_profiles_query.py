"""Regression contracts for data profiles query."""


from dataclasses import replace

from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.knowledge.intelligence_contracts import KnowledgeKey
from tests.profile_case import ProfileCase


class DataProfilesQueryTests(ProfileCase):
    def test_account_scoped_catalog_and_profile_read_only(self):
        self.execute()
        self.assertTrue(self.reader.report("profiles")["rows"])
        self.directory(writable=False)
        part=self.partition()
        key=KnowledgeKey.from_evidence(part["evidence"],"field_semantics","z")
        self.assertEqual(self.repo.latest(key)["status"],"AVAILABLE")
        with self.assertRaises(ValueError):self.repo.latest(replace(key,account_namespace="c"*64))
        with self.assertRaises(TaskStorageError):self.repo.publish(key,{},expected=None)
