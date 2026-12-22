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
        for module in ("database_account.py", "catalog.py", "database_groups.py", "group_receipts.py",
                       "jobs.py", "history.py", "audit.py"):
            self.assertTrue((runtime / module).is_file(), module)
        source = (runtime / "database_account.py").read_text(encoding="utf-8")
        self.assertIn("class DatabaseAccount:", source)
        self.assertIn("self.transport = BrainTransport(self.client)", source)
        self.assertNotIn("state.store", source)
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
        source = (self.brain / "runtime" / "transport.py").read_text(encoding="utf-8")
        self.assertIn("class BrainTransport:", source)
        self.assertIn("self.client.request(", source)
        composition = (self.brain / "runtime" / "database_account.py").read_text(encoding="utf-8")
        self.assertIn("BrainHttpClient(credentials=credentials)", composition)



if __name__ == "__main__":
    unittest.main()
