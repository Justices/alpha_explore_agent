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
    "design/DATA_PROFILE_REQUIREMENTS.md",
    "design/OFFLINE_VALIDATION.md",
    "deploy/POSTGRESQL.md",
    "workbench/frontend/README.md",
)
LINK = re.compile(r"\]\(([^)\s]+)(?:\s+[^)]*)?\)")


class CurrentDocumentationLinks(unittest.TestCase):
    def test_canonical_design_documents_only(self):
        actual = {
            path.relative_to(ROOT).as_posix()
            for directory in (ROOT / "design", ROOT / "docs")
            for path in directory.rglob("*")
            if path.is_file() and path.suffix.lower() in {".md", ".rst", ".adoc"}
        }
        expected = {name for name in ACTIVE if name.startswith("design/")}
        self.assertEqual(actual, expected, "Merge new design material into the canonical documents")
        reports = ROOT / "design/validation"
        self.assertEqual(
            [p.name for p in reports.glob("*_20??????.*") if p.is_file()],
            [],
            "Keep dated reports in the test output directory",
        )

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
                            resolved.is_relative_to(ROOT)
                            and (resolved.is_dir() if target.endswith("/") else resolved.is_file()),
                            f"broken documentation link: {name} -> {href}",
                        )


if __name__ == "__main__":
    unittest.main()
