"""Architecture checks for candidate result processing."""
from pathlib import Path
import unittest


class ReceiptVerifierArchitectureTests(unittest.TestCase):
    def test_receipt_verifier_is_a_domain_service(self):
        root = (Path(__file__).resolve().parents[1] /
                "alpha_research" / "workflows" / "regular")
        source = (root / "receipt_verifier.py").read_text(encoding="utf-8")
        self.assertIn("class ReceiptVerifier:", source)
        self.assertFalse((root / "candidate_audit.py").exists())
        agent_batch = (root.parents[1] / "application" / "regular_composition.py").read_text(encoding="utf-8")
        self.assertIn("from alpha_research.workflows.regular.receipt_verifier import ReceiptVerifier", agent_batch)


if __name__ == "__main__":
    unittest.main()
