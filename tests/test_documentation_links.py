"""Check local references in the canonical Markdown entrypoints."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ACTIVE = (
    "README.md",
    "AGENTS.md",
    "design/CURRENT_DESIGN.md",
    "design/RESEARCH_SCOPE.md",
    # Product requirements maintained under the project agent contract.
    "design/DATA_PROFILE_REQUIREMENTS.md",
    "design/OFFLINE_VALIDATION.md",
    # Explicitly approved Workbench functional ownership and refactoring design.
    "design/WORKBENCH_REFACTOR_DESIGN.md",
)
LINK = re.compile(r"\]\(([^)\s]+)(?:\s+[^)]*)?\)")


class CurrentDocumentationLinks(unittest.TestCase):
    def test_canonical_design_documents_only(self):
        actual = {path.relative_to(ROOT).as_posix()
                  for directory in (ROOT / "design", ROOT / "docs")
                  for path in directory.rglob("*")
                  if path.is_file() and path.suffix.lower() in {".md", ".rst", ".adoc"}}
        expected = {name for name in ACTIVE if name.startswith("design/")}
        self.assertEqual(actual, expected,
                         "Merge new design material into the canonical documents")
        self.assertFalse((ROOT / "design/G_ACCEPTANCE_MATRIX.md").exists())

    def test_vue_migration_map_is_in_the_canonical_design_document(self):
        design = (ROOT / "design/CURRENT_DESIGN.md").read_text(encoding="utf-8")
        self.assertIn("## 13. Vue 工作台正式入口与旧版功能迁移", design)
        self.assertIn("`action=adopt`", design)
        self.assertFalse((ROOT / "design/VUE_MIGRATION_MATRIX.md").exists())

    def test_local_links_resolve(self):
        for name in ACTIVE:
            source = ROOT / name
            self.assertTrue(source.is_file(), name)
            for href in LINK.findall(source.read_text(encoding="utf-8")):
                if href.startswith(("#", "/", "mailto:", "data:")) or "://" in href:
                    continue
                target = href.split("#", 1)[0].split("?", 1)[0]
                if target:
                    with self.subTest(source=name, href=href):
                        resolved = (source.parent / target).resolve()
                        self.assertTrue(
                            resolved.is_relative_to(ROOT) and resolved.is_file(),
                            f"broken documentation link: {name} -> {href}",
                        )


if __name__ == "__main__":
    unittest.main()
