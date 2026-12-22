"""Regression contracts for catalog parallel maintenance."""


from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from alpha_research.application.catalog_composition import open_catalog_maintenance
from alpha_research.domain.catalog_storage import CatalogStorageError
from tests.catalog_case import DATASETS, FIELDS, OPERATORS, CatalogCase
from tests.test_postgresql_catalog import SETTINGS, THEMES


class ParallelCatalogMaintenanceTests(CatalogCase):
    def test_workbench_can_prepare_and_refresh_catalogs_while_two_tasks_run(self):
        one,_=self.start()
        from alpha_research.domain.requests import SuperRequest
        from tests.database_case import resolved
        self.lease=uuid4()
        two,_=self.start(self.register(resolved(SuperRequest("scope","USA"))))
        self.assertNotEqual(one["task_id"],two["task_id"])
        self.prepare(FIELDS)
        self.refresh(OPERATORS)
        self.assertEqual(self.occupied(),4)

    def test_new_research_scope_can_fill_missing_cache_while_another_task_runs(self):
        self.start()
        self.prepare(replace(DATASETS,universe="ALT"))
        self.assertEqual(self.occupied(),2)

    def test_refresh_during_unknown_submission_preserves_charge_and_slots(self):
        grant, charged = self.charged()
        occupied = self.occupied()
        self.assertGreater(occupied, 0)
        self.client.request = type(self.client).request.__get__(self.client)
        for key in (OPERATORS, SETTINGS, DATASETS, FIELDS, THEMES):
            with self.subTest(catalog=key.kind):
                self.refresh(key)
                self.assertEqual(self.occupied(), occupied)
                current = self.groups.read(grant.research_id, "one")
                self.assertEqual(current["charged_at"], charged["charged_at"])
                self.assertEqual(self.posts, [])
        self.assertEqual(self.paths().count("/operators"), 2)

    def test_slow_refresh_does_not_hold_task_supervisor_or_slot_allocator(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        entered,release=Event(),Event()
        request=self.client.request
        def pause(*args,**kwargs):
            entered.set()
            self.assertTrue(release.wait(10))
            return request(*args,**kwargs)
        with patch.object(self.client,"request",side_effect=pause), ThreadPoolExecutor(1) as pool:
            future=pool.submit(self.refresh,OPERATORS)
            try:
                self.assertTrue(entered.wait(5))
                self.start()
                self.assertEqual(self.occupied(),2)
            finally:
                release.set()
            self.assertEqual(future.result().key,OPERATORS)

    def test_failed_refresh_keeps_the_prior_snapshot_and_case_reference(self):
        use,saved=self.pin(FIELDS)
        self.fail_fetch(FIELDS)
        self.assertEqual(self.page(FIELDS)["version"],use.version)
        self.assertEqual(self.frozen(use,saved),saved)

    def test_shutdown_still_rejects_catalog_maintenance(self):
        with self.assertRaises(CatalogStorageError):
            with open_catalog_maintenance(environment={}) as service:
                service.refresh(OPERATORS,self.runtime.catalog_maintenance)
        self.assertFalse(self.client.calls)
