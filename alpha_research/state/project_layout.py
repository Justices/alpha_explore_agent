"""Locate canonical checkout inputs or the same inputs retained in a package."""

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ProjectLayout:
    checkout: Path | None
    rules: Path
    scope: Path

    @classmethod
    def discover(cls):
        package = Path(__file__).resolve().parents[1]
        checkout = package.parent
        if (checkout / "pyproject.toml").is_file() and (
            checkout / "AGENTS.md"
        ).is_file():
            return cls(
                checkout,
                checkout / "AGENTS.md",
                checkout / "design" / "RESEARCH_SCOPE.md",
            )
        resources = package / "resources"
        return cls(None, resources / "AGENTS.md", resources / "RESEARCH_SCOPE.md")

    def catalog_root(self, state_root):
        # An installed package is read-only; account snapshots remain writable
        # user data. A source checkout retains its shared knowledge directory.
        return (
            self.checkout if self.checkout is not None else Path(state_root)
        ) / "knowledge"
