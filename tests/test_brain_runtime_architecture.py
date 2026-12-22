"""Architecture checks for the single BRAIN HTTP client and modular runtime."""

from pathlib import Path
import unittest


class BrainRuntimeArchitectureTests(unittest.TestCase):
    def setUp(self):
        self.brain = Path(__file__).resolve().parents[1] / "alpha_research" / "integrations" / "brain"

    def test_one_client_owns_http_session_and_authentication(self):
        client = (self.brain / "client.py").read_text(encoding="utf-8")
        self.assertIn("class BrainHttpClient:", client)
        self.assertIn("requests.Session()", client)
        for path in self.brain.rglob("*.py"):
            if path.name == "client.py":
                continue
            source = path.read_text(encoding="utf-8")
            self.assertNotIn("requests.Session()", source, str(path))


if __name__ == "__main__":
    unittest.main()
