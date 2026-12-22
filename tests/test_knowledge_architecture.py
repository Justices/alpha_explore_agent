"""Architecture checks for the provenance-first knowledge domain."""
from pathlib import Path
import unittest


class KnowledgeArchitectureTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(__file__).resolve().parents[1] / "alpha_research"

    def test_knowledge_service_is_a_composition_root(self):
        source = (self.root / "application" / "knowledge_composition.py").read_text(encoding="utf-8")
        self.assertLessEqual(len(source.splitlines()), 90)
        self.assertIn("def manage_knowledge(", source)
        self.assertIn("with open_knowledge_journal() as journal:", source)
        self.assertIn("EvidenceRetriever(journal)", source)
        self.assertNotIn("state.postgresql", source)
        self.assertFalse((self.root / "knowledge.py").exists())

    def test_knowledge_capabilities_are_separated(self):
        package = self.root / "knowledge"
        for module in ("common.py", "rules.py", "retrieval.py",
                       "remedies.py", "notes.py"):
            self.assertTrue((package / module).is_file(), module)
        for path in package.glob("*.py"):
            if path.name == "__init__.py":
                continue
            source = path.read_text(encoding="utf-8")
            self.assertNotIn("alpha_research.knowledge import", source, str(path))


if __name__ == "__main__":
    unittest.main()
