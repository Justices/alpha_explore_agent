"""Architecture checks for candidate result processing."""
from pathlib import Path
import unittest


class ResultProcessorArchitectureTests(unittest.TestCase):
    def test_result_processor_is_a_domain_service(self):
        root = (Path(__file__).resolve().parents[1] /
                "alpha_research" / "workflows" / "regular")
        source = (root / "result_processor.py").read_text(encoding="utf-8")
        self.assertIn("class ResultProcessor:", source)
        self.assertFalse((root / "candidate_audit.py").exists())
        agent_batch = (root / "agent" / "__init__.py").read_text(encoding="utf-8")
        self.assertIn("from alpha_research.workflows.regular.result_processor import ResultProcessor", agent_batch)


if __name__ == "__main__":
    unittest.main()
