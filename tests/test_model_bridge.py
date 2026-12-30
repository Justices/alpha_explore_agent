"""Regression contracts for model bridge."""


from alpha_research.application.catalog_composition import open_catalog_queries
from alpha_research.application.database_catalog import DatabaseCatalog
from alpha_research.domain.catalog_storage import CatalogKey, CatalogStorageError
from tests.model_case import ModelCase


class ModelEvidenceGatewayTests(ModelCase):
    def test_read_scoped_fields_and_persist_hash_only(self):
        version = self.seed()
        self.env["ALPHA_RESEARCH_DB_READ_DSN"] = self.dsn + " user=catalog_reader"
        with open_catalog_queries(environment=self.env) as reader:
            active, doc = reader.document(CatalogKey("fields","USA",1,"TOP","demo"))
        self.assertEqual(version, active)
        self.assertEqual({r["id"] for r in doc["fields"]},{"a","z"})
        self.assertNotIn("fields", vars(version))

    def test_model_cannot_request_simulation_recovery_tag_or_submit(self):
        for command in ("simulate_batch","simulate_super","resume_simulation_batch","tag_alpha","submit_alpha","set_case","get_user_alphas"):
            with self.assertRaises(ValueError):
                DatabaseCatalog(None,None,None).call(command)
        self.assertEqual(self.client.calls,[])

    def test_cannot_add_arbitrary_parameters_or_cross_dataset_ids(self):
        with self.assertRaises(CatalogStorageError):
            CatalogKey("datasets","USA",1,"TOP","demo")
        with self.assertRaises(CatalogStorageError):
            CatalogKey("fields","USA",1,"TOP","")
        self.assertEqual(self.client.calls,[])
