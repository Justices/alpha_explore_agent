"""Retain the canonical research contract as package data at build time."""

from pathlib import Path
from setuptools import setup
from setuptools.command.build_py import build_py


class BuildResearchPackage(build_py):
    rule_sources = ("AGENTS.md", "design/RESEARCH_SCOPE.md")

    def run(self):
        super().run()
        project = Path(__file__).resolve().parent
        target = Path(self.build_lib) / "alpha_research" / "resources"
        self.mkpath(str(target))
        for relative in self.rule_sources:
            self.copy_file(str(project / relative), str(target / Path(relative).name))

    def get_outputs(self, include_bytecode=True):
        outputs = super().get_outputs(include_bytecode)
        target = Path(self.build_lib) / "alpha_research" / "resources"
        return list(
            dict.fromkeys(
                [
                    *outputs,
                    *(str(target / Path(source).name) for source in self.rule_sources),
                ]
            )
        )


setup(cmdclass={"build_py": BuildResearchPackage})
