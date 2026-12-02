"""Architecture checks for the single BRAIN HTTP client and modular runtime."""
from pathlib import Path
import unittest


class BrainRuntimeArchitectureTests(unittest.TestCase):
    def setUp(self):
        self.brain = (Path(__file__).resolve().parents[1] /
                      "alpha_research" / "integrations" / "brain")

    def test_runtime_is_composed_from_domain_capabilities(self):
        runtime = self.brain / "runtime"
        self.assertTrue((runtime / "__init__.py").is_file())
        for module in ("core.py", "catalog.py", "simulation.py", "jobs.py", "history.py", "audit.py"):
            self.assertTrue((runtime / module).is_file(), module)
        source = (runtime / "__init__.py").read_text(encoding="utf-8")
        self.assertIn("class PlatformRuntime(RuntimeCoreMixin, CatalogMixin, SimulationJobsMixin,", source)
        self.assertIn("SimulationHistoryMixin, SimulationMixin, AuditMixin):", source)
        self.assertFalse((self.brain / "runtime.py").exists())

    def test_one_client_owns_http_session_and_authentication(self):
        client = (self.brain / "client.py").read_text(encoding="utf-8")
        self.assertIn("class BrainHttpClient:", client)
        self.assertIn("requests.Session()", client)
        for path in self.brain.rglob("*.py"):
            if path.name == "client.py":
                continue
            source = path.read_text(encoding="utf-8")
            self.assertNotIn("requests.Session()", source, str(path))

    def test_runtime_uses_canonical_http_client(self):
        source = (self.brain / "runtime" / "__init__.py").read_text(encoding="utf-8")
        self.assertIn("PlatformError", source)
        self.assertIn("ManualCatalogRequired", source)
        self.assertIn("from alpha_research.integrations.brain.client import BrainHttpClient", source)


if __name__ == "__main__":
    unittest.main()
