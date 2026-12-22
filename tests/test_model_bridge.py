from alpha_research.application.model_probe import offline_probe

"""Regression contracts for model bridge."""


from unittest.mock import Mock, patch

from alpha_research.agents.model_contracts import ProviderResponse
from alpha_research.application.catalog_composition import open_catalog_queries
from alpha_research.application.database_catalog import DatabaseCatalog
from alpha_research.application.model_probe import ModelProbeError, prepare_probe
from alpha_research.domain.catalog_storage import CatalogKey, CatalogStorageError
from alpha_research.orchestration.evidence.gateway import (
    READ_ACTIONS,
    ModelGatewayPermissionError,
    _digest,
)
from tests.database_case import CONFIG
from tests.model_case import ModelCase
from tests.test_postgresql_catalog import _cli


class ModelProbeTests(ModelCase):
    def test_dry_run_never_constructs_or_invokes_backend(self):
        effective, report = prepare_probe(CONFIG["model"], role="research_lead")
        self.assertEqual(report["provider"], "mock")
        self.assertEqual(effective["task_roles"]["model_probe"], "research_lead")
        self.assertEqual(self.client.calls, [])

    def test_exact_mock_contract_is_audited_once(self):
        self.probe_route()
        provider = Mock(return_value=self.response)
        roles = ["research_lead"]
        state = offline_probe(self.journal, "check", roles, provider)
        self.assertEqual(offline_probe(self.journal, "check", roles, provider), state)
        provider.assert_called_once()
        self.assertEqual(state["attempts"][0]["response"], self.response.decision)
        self.assertEqual(state["status"], "COMPLETE")

    def test_model_response_is_strictly_checked_not_executed(self):
        self.probe_route()
        before = list(self.client.calls)
        provider = Mock(return_value=ProviderResponse.create(dict(self.response.decision, tools=[{"action":"simulate_batch"}])))
        with self.assertRaisesRegex(ModelProbeError, "CONTRACT_MISMATCH"):
            offline_probe(self.journal,"check",["research_lead","research_executor"],provider)
        self.assertEqual(self.client.calls, before)
        self.assertEqual(self.journal.read("check")["status"], "CONTRACT_MISMATCH")

    def test_wrong_role_fail_closed(self):
        with self.assertRaises(ModelProbeError):
            prepare_probe(CONFIG["model"],role="unknown")

    def test_cli_smoke_is_always_offline_without_authorization(self):
        with patch("subprocess.run",side_effect=AssertionError), self.assertRaises(SystemExit) as exc:
            _cli(self.root, "models","smoke","--role","research_lead")
        self.assertEqual(exc.exception.code,2)

    def test_cli_smoke_requires_explicit_role(self):
        with self.assertRaises(ModelProbeError):
            prepare_probe(CONFIG["model"],role=None)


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
            self.assertNotIn(command, READ_ACTIONS)
            with self.assertRaises(ValueError):
                DatabaseCatalog(None,None,None).call(command)
        self.assertEqual(self.client.calls,[])

    def test_cannot_add_arbitrary_parameters_or_cross_dataset_ids(self):
        with self.assertRaises(CatalogStorageError):
            CatalogKey("datasets","USA",1,"TOP","demo")
        with self.assertRaises(CatalogStorageError):
            CatalogKey("fields","USA",1,"TOP","")
        self.assertEqual(self.client.calls,[])

    def test_bad_response_is_not_stored_as_verified_evidence(self):
        with self.assertRaises(ModelGatewayPermissionError):
            _digest({"broken":float("nan")})
        self.assertEqual(self.sql("SELECT count(*) FROM ar.research_evidence WHERE account_id=%s"),0)
