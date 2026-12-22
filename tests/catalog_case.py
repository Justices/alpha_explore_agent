"""Role-separated catalog reads, publication and research inputs on the disposable cluster."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from functools import partial
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from alpha_research.application.catalog_composition import (
    open_catalog_inputs,
    open_catalog_maintenance,
    open_catalog_queries,
)
from alpha_research.application.catalog_operations import freeze_catalog_inputs
from alpha_research.application.database_catalog import DatabaseCatalog
from alpha_research.domain.catalog_storage import CatalogStorageError, CatalogUse
from alpha_research.domain.platform_failures import PlatformError
from tests.database_case import DatabaseCase
from tests.test_postgresql_catalog import FIELDS, DATASETS, OPERATORS, OWNER


class CatalogCase(DatabaseCase):
    def setUp(self):
        super().setUp()
        self.env.update(
            ALPHA_RESEARCH_DB_READ_DSN=self.dsn + " user=catalog_reader",
            ALPHA_RESEARCH_DB_EVIDENCE_DSN=self.dsn + " user=catalog_evidence",
        )
        self.service = self.new_catalog()

    def new_catalog(self):
        return DatabaseCatalog(
            partial(open_catalog_queries, environment=self.env),
            partial(open_catalog_maintenance, environment=self.env),
            self.runtime,
        )

    def page(self, key, **options):
        with open_catalog_queries(environment=self.env) as reader:
            return reader.read_current(key, **options)

    def prepare(self, key):
        return self.service.document(key, prepare=True)

    def paths(self):
        return [path for _, path, _ in self.client.calls]

    def pin(self, key=FIELDS, members=None, owner=OWNER):
        version, _ = self.prepare(key)
        use = CatalogUse(version, key.kind, members)
        with open_catalog_inputs(environment=self.env) as txn:
            (saved,) = freeze_catalog_inputs(txn, owner, (use,))
        return use, saved

    def frozen(self, use, saved, owner=OWNER):
        with open_catalog_inputs(environment=self.env, readonly=True) as reader:
            return reader.read_input(saved.evidence_id, owner, use)

    def invalidate(self, key):
        if key == OPERATORS:
            self.admin.execute(
                "UPDATE ar.platform_account SET operators_at=now()-interval '40 days' WHERE account_id=%s",
                (self.account,),
            )
        elif key == DATASETS:
            self.admin.execute(
                "UPDATE ar.platform_scope SET datasets_at=now()-interval '40 days' WHERE account_id=%s AND datasets_at IS NOT NULL",
                (self.account,),
            )
        elif key == FIELDS:
            self.admin.execute(
                "UPDATE ar.platform_dataset SET fields_at=now()-interval '40 days' WHERE dataset_key=%s",
                (self.page(FIELDS)["version"].catalog_id,),
            )
        else:
            raise AssertionError(key)
        self.assertFalse(self.page(key)["catalog_snapshot_fresh"])

    def preserve(self, key=FIELDS, *, members=None, expire=False):
        use, saved = self.pin(key, members)
        if expire:
            self.invalidate(key)
        endpoint = {FIELDS: "/data-fields", DATASETS: "/data-sets", OPERATORS: "/operators"}[key]
        self.client.data[endpoint][0]["description"] = "new version"
        fresh = self.refresh(key)
        self.assertNotEqual(use.version, fresh)
        self.assertEqual(self.frozen(use, saved), saved)
        self.assertNotIn(b"new version", saved.raw)
        return use, saved, fresh

    def reject_pin(self, partition=FIELDS, **changes):
        use, saved = self.pin(partition)
        count = len(self.client.calls)
        with self.assertRaises(CatalogStorageError):
            self.frozen(replace(use, version=replace(use.version, **changes)), saved)
        self.assertEqual(len(self.client.calls), count)
        self.assertEqual(self.frozen(use, saved), saved)

    def warm(self, key, paths):
        version, document = self.prepare(key)
        self.assertEqual(self.new_catalog().document(key, prepare=True), (version, document))
        self.assertEqual(self.paths(), paths)
        return version

    def parallel(self, key, path):
        wait = Barrier(2)

        def read(i):
            wait.wait(10)
            return self.prepare(key)

        with ThreadPoolExecutor(max_workers=2) as pool:
            left, right = pool.map(read, range(2))
        self.assertEqual(left, right)
        self.assertEqual(self.paths().count(path), 1)

    def fail_fetch(self, key):
        with patch.object(
            self.client, "request", side_effect=PlatformError("platform request returned HTTP 400")
        ) as send:
            with self.assertRaises(PlatformError) as error:
                self.refresh(key)
            self.assertEqual(send.call_count, 1)
        return error.exception

    def pending_refresh(self, key):
        grant, charged = self.charged()
        occupied = self.occupied()
        self.assertGreater(occupied, 0)
        self.client.request = type(self.client).request.__get__(self.client)
        self.refresh(key)
        self.assertEqual(self.occupied(), occupied)
        self.assertEqual(self.groups.read(grant.research_id, "one")["charged_at"], charged["charged_at"])
        self.assertEqual(self.posts, [])

    def distinct_owners(self, key):
        first, saved = self.pin(key)
        owner = replace(OWNER, owner_id=uuid4().hex)
        second, other = self.pin(key, owner=owner)
        self.assertEqual(first, second)
        self.assertNotEqual(other.evidence_id, saved.evidence_id)
        with self.assertRaises(CatalogStorageError):
            self.frozen(first, saved, owner)
