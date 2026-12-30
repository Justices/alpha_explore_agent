"""Architecture checks for the Workbench module boundaries."""

from pathlib import Path
import unittest


class WorkbenchArchitectureTests(unittest.TestCase):
    def setUp(self):
        self.project = Path(__file__).resolve().parents[1]
        self.workbench = self.project / "workbench"

    def test_directory_uses_the_catalog_contract(self):
        adapter = (self.workbench / "application" / "database_directory.py").read_text(encoding="utf-8")
        self.assertIn("CatalogKey", adapter)
        self.assertNotIn("BrainHttpClient", adapter)

    def test_intelligence_domain_ports_do_not_import_concrete_runtime_or_workbench(self):
        for name in (
            "data_intelligence.py",
            "research_intelligence.py",
        ):
            source = (self.project / "alpha_research" / name).read_text(encoding="utf-8")
            self.assertNotIn("from workbench", source)
            self.assertNotIn("from alpha_research.integrations", source)
            self.assertNotIn("from alpha_research.workflows", source)
        query = (self.project / "alpha_research/integrations/brain/catalog_discovery.py").read_text(
            encoding="utf-8"
        )
        self.assertNotIn("self.service", query)
        self.assertNotIn(".transport.client", query)

    def test_workbench_and_runtime_connections_use_owner_contracts(self):
        workspace = (self.workbench / "application" / "workspace.py").read_text(encoding="utf-8")
        service = (self.project / "alpha_research/application/runtime_host.py").read_text(encoding="utf-8")
        self.assertNotIn(".transport.client", workspace)
        self.assertNotIn(".account.client", workspace)
        self.assertNotIn("self.account.client.", service)


if __name__ == "__main__":
    unittest.main()
