"""Architecture checks for the Workbench module boundaries."""
from pathlib import Path
import unittest


class WorkbenchArchitectureTests(unittest.TestCase):
    def setUp(self):
        self.project = Path(__file__).resolve().parents[1]
        self.workbench = self.project / "workbench"

    def test_server_is_a_composition_root(self):
        source = (self.workbench / "serve.py").read_text(encoding="utf-8")
        self.assertLessEqual(len(source.splitlines()), 120)
        self.assertTrue((self.workbench / "http" / "handler.py").is_file())

    def test_workbench_modules_are_grouped_by_responsibility(self):
        expected = (
            "api/requests.py",
            "persistence/records.py",
            "http/handler.py",
            "application/database_directory.py",
        )
        for relative in expected:
            self.assertTrue((self.workbench / relative).is_file(), relative)
        for legacy in (
                "parallel_tasks.py", "platform_catalog.py", "runtime_models.py",
                "runtime_recovery.py", "child_process.py", "tasks/manager.py",
                "platform/models.py", "platform/recovery.py", "process/child.py"):
            self.assertFalse((self.workbench / legacy).exists(), legacy)

    def test_platform_foundation_and_data_cognition_do_not_import_workbench(self):
        foundation = self.project / "alpha_research" / "integrations" / "brain" / "runtime" / "catalog.py"
        cognition = self.project / "alpha_research" / "data_intelligence.py"
        for path in (foundation, cognition):
            source = path.read_text(encoding="utf-8")
            self.assertNotIn("from workbench", source)
            self.assertNotIn("from alpha_research.workflows", source)
        adapter = (self.workbench / "application" / "database_directory.py").read_text(encoding="utf-8")
        self.assertIn("CatalogKey", adapter)
        self.assertNotIn("BrainHttpClient", adapter)

    def test_intelligence_domain_ports_do_not_import_concrete_runtime_or_workbench(self):
        for name in ("data_intelligence.py", "research_intelligence.py",
                     "knowledge/taxonomy.py", "knowledge/taxonomy_publication.py",
                     "knowledge/intelligence_contracts.py", "knowledge/taxonomy_query.py",
                     "knowledge/classification_graph.py", "knowledge/taxonomy_refresh.py",
                     "knowledge/cognition_discovery.py", "knowledge/taxonomy_discovery.py",
                     "knowledge/direction_discovery.py"):
            source = (self.project / "alpha_research" / name).read_text(encoding="utf-8")
            self.assertNotIn("from workbench", source)
            self.assertNotIn("from alpha_research.integrations", source)
            self.assertNotIn("from alpha_research.workflows", source)
            self.assertNotIn("from alpha_research.knowledge.intelligence_repository", source)
        query = (self.project / "alpha_research/integrations/brain/catalog_discovery.py").read_text(encoding="utf-8")
        self.assertNotIn("self.service", query)
        self.assertNotIn(".transport.client", query)

    def test_workbench_and_runtime_connections_use_owner_contracts(self):
        workspace = (self.workbench / "application" / "workspace.py").read_text(encoding="utf-8")
        account = (self.project / "alpha_research/integrations/brain/runtime/database_account.py").read_text(encoding="utf-8")
        service = (self.project / "alpha_research/application/runtime_host.py").read_text(encoding="utf-8")
        self.assertNotIn(".transport.client", workspace)
        self.assertNotIn(".account.client", workspace)
        self.assertIn("self._host.replace_credentials(credentials)", workspace)
        self.assertIn("def verify_identity(self, credentials)", account)
        self.assertIn("def replace_credentials(self, credentials)", account)
        self.assertIn("account.verify_identity(credentials)", service)
        self.assertNotIn("self.account.client.", service)

    def test_task_manager_does_not_depend_on_http_entrypoints(self):
        source = (self.project / "alpha_research" / "application" / "database_supervisor.py").read_text(encoding="utf-8")
        self.assertIn("class DatabaseSupervisor:", source)
        self.assertNotIn("from workbench", source)


if __name__ == "__main__":
    unittest.main()
