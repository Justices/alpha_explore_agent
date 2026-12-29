"""Retain the canonical research contract as package data at build time."""

from pathlib import Path
from setuptools import setup
from setuptools.command.build_py import build_py


class BuildResearchPackage(build_py):
    def deployment_files(self):
        project = Path(__file__).resolve().parent
        package = Path(self.build_lib) / "alpha_research"
        target = package / "resources"
        for relative in ("AGENTS.md", "design/RESEARCH_SCOPE.md", "deploy/POSTGRESQL.md"):
            yield project / relative, target / Path(relative).name
        for name in ("install_postgresql.py", "postgresql_transfer.py"):
            yield project / "scripts" / name, package / "db_admin" / name
        for glob in ("research_schema.sql", "*_service.sql", "*_access.sql"):
            for source in sorted((project / "design" / "postgresql").glob(glob)):
                yield source, target / "postgresql" / source.name

    def run(self):
        super().run()
        for source, target in self.deployment_files():
            self.mkpath(str(target.parent))
            self.copy_file(str(source), str(target))

    def get_outputs(self, include_bytecode=True):
        outputs = super().get_outputs(include_bytecode)
        return list(dict.fromkeys([*outputs, *(str(target) for _, target in self.deployment_files())]))


setup(cmdclass={"build_py": BuildResearchPackage})
