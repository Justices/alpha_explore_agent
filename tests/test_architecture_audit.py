"""Contract tests for the static architecture scanner; fixtures never import app code."""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "alpha_architecture_audit", ROOT / "scripts" / "check_architecture.py"
)
AUDIT = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(AUDIT)


class ArchitectureAuditTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        for folder in ("alpha_research", "workbench", "tests", "scripts", "deploy"):
            (self.root / folder).mkdir()
        for path in (
            "alpha_research/__init__.py",
            "alpha_research/__main__.py",
            "alpha_research/cli.py",
            "workbench/__init__.py",
            "workbench/serve.py",
            "setup.py",
        ):
            (self.root / path).write_text("", encoding="utf-8")
        (self.root / "pyproject.toml").write_text(
            "[tool.setuptools.package-data]\n", encoding="utf-8"
        )

    def test_scan_rejects_import_of_another_owners_private_contract(self):
        (self.root / "alpha_research/source.py").write_text("def _hidden(): return 1", encoding="utf-8")
        (self.root / "workbench/api.py").write_text(
            "from alpha_research.source import _hidden as read", encoding="utf-8")
        with patch.object(AUDIT, "ROOT", self.root):
            self.assertTrue(any("private import" in error for error in AUDIT.scan()["errors"]))

    def test_scan_includes_function_local_imports_in_cycle_graph(self):
        (self.root / "alpha_research/a.py").write_text(
            "import alpha_research.b\n", encoding="utf-8"
        )
        (self.root / "alpha_research/b.py").write_text(
            "def delayed():\n    import alpha_research.a\n",
            encoding="utf-8",
        )
        with patch.object(AUDIT, "ROOT", self.root):
            report = AUDIT.scan()
        self.assertTrue(any(
            set(cycle) == {"alpha_research.a", "alpha_research.b"}
            for cycle in report["dependency_cycles"]
        ))

    def test_scan_reports_duplicate_dead_code_and_unused_import_candidates(self):
        (self.root / "alpha_research/a.py").write_text(
            "import json\n"
            "import alpha_research_external\n"
            "def repeated(): return 1\n"
            "def repeated(): return 2\n"
            "def orphan(): return 3\n",
            encoding="utf-8",
        )
        with patch.object(AUDIT, "ROOT", self.root):
            report = AUDIT.scan()
        diagnostics = report["diagnostics"]
        self.assertFalse(any("missing module alpha_research_external" in error
                             for error in report["errors"]))
        self.assertTrue(diagnostics["duplicate_definitions_in_scope"])
        self.assertTrue(any(
            row["name"] == "orphan"
            for row in diagnostics["unreferenced_top_level_definitions"]
        ))
        self.assertTrue(any(
            row["name"] == "json"
            for row in diagnostics["unused_import_candidates"]
        ))
        (self.root / "alpha_research/b.py").write_text(
            "DEFAULT_LIMIT = 20\n", encoding="utf-8"
        )
        (self.root / "alpha_research/a.py").write_text(
            "DEFAULT_LIMIT = 20\n", encoding="utf-8"
        )
        with patch.object(AUDIT, "ROOT", self.root):
            report = AUDIT.scan()
        self.assertTrue(report["diagnostics"]["duplicate_module_constants"])

    def test_imported_public_symbols_are_not_misreported_as_dead_code(self):
        (self.root / "alpha_research/a.py").write_text(
            "def exported(): return 1\n", encoding="utf-8"
        )
        (self.root / "alpha_research/b.py").write_text(
            "from alpha_research.a import exported\n", encoding="utf-8"
        )
        with patch.object(AUDIT, "ROOT", self.root):
            report = AUDIT.scan()
        self.assertFalse(any(
            row["module"] == "alpha_research.a" and row["name"] == "exported"
            for row in report["diagnostics"]["unreferenced_top_level_definitions"]
        ))

    def test_support_sources_are_references_but_not_production_reachability(self):
        (self.root / "alpha_research/a.py").write_text(
            "def tested(): return 1\n"
            "def deployed(): return 2\n"
            "def scripted(): return 3\n"
            "def orphan(): return 4\n",
            encoding="utf-8",
        )
        (self.root / "tests/test_a.py").write_text(
            "from alpha_research.a import tested\ntested()\n", encoding="utf-8")
        (self.root / "deploy/launch.py").write_text(
            "from alpha_research.a import deployed\ndeployed()\n", encoding="utf-8")
        (self.root / "scripts/check_a.py").write_text(
            "from alpha_research.a import scripted\nscripted()\n", encoding="utf-8")
        with patch.object(AUDIT, "ROOT", self.root):
            diagnostics = AUDIT.scan()["diagnostics"]
        self.assertEqual(
            {row["name"] for row in diagnostics["unreferenced_top_level_definitions"]}, {"orphan"})
        self.assertEqual(
            {row["name"] for row in diagnostics["support_only_top_level_definitions"]},
            {"tested", "deployed", "scripted"})

    def test_literal_exports_are_not_unused_imports(self):
        (self.root / "alpha_research/a.py").write_text(
            "from pathlib import Path\n"
            "from datetime import date, datetime, timedelta\n"
            "__all__ = ['Path']\n"
            "__all__.append('date')\n"
            "__all__.extend(['datetime'])\n",
            encoding="utf-8",
        )
        with patch.object(AUDIT, "ROOT", self.root):
            diagnostics = AUDIT.scan()["diagnostics"]
        self.assertEqual(
            {row["name"] for row in diagnostics["unused_import_candidates"]}, {"timedelta"})

    def test_scan_rejects_workflow_dependency_on_workbench_adapters(self):
        (self.root / "alpha_research/workflows").mkdir()
        (self.root / "alpha_research/workflows/__init__.py").write_text("", encoding="utf-8")
        (self.root / "alpha_research/workflows/example.py").write_text(
            "from workbench.http import handler\n", encoding="utf-8"
        )
        with patch.object(AUDIT, "ROOT", self.root):
            report = AUDIT.scan()
        self.assertTrue(any("workflow depends on CLI / Workbench" in error
                            for error in report["errors"]))

    def test_state_persistence_cannot_depend_on_workflow_aggregates(self):
        (self.root / "alpha_research/state").mkdir()
        (self.root / "alpha_research/state/__init__.py").write_text("", encoding="utf-8")
        (self.root / "alpha_research/workflows").mkdir()
        (self.root / "alpha_research/workflows/__init__.py").write_text("", encoding="utf-8")
        (self.root / "alpha_research/workflows/optimization").mkdir()
        (self.root / "alpha_research/workflows/optimization/__init__.py").write_text("", encoding="utf-8")
        (self.root / "alpha_research/workflows/optimization/aggregate.py").write_text(
            "class OptimizationRun: pass\n", encoding="utf-8"
        )
        (self.root / "alpha_research/state/codec.py").write_text(
            "from alpha_research.workflows.optimization.aggregate import OptimizationRun\n",
            encoding="utf-8",
        )
        with patch.object(AUDIT, "ROOT", self.root):
            report = AUDIT.scan()
        self.assertTrue(any("infrastructure depends on application/control plane" in error
                            for error in report["errors"]))

    def test_dependency_rules_include_package_initializers(self):
        (self.root / "workbench/__init__.py").write_text(
            "from alpha_research.workflows import regular\n",
            encoding="utf-8",
        )
        (self.root / "alpha_research/workflows/regular").mkdir(parents=True)
        (self.root / "alpha_research/workflows/regular/__init__.py").write_text(
            "", encoding="utf-8"
        )
        with patch.object(AUDIT, "ROOT", self.root):
            report = AUDIT.scan()
        self.assertTrue(any("Workbench adapter bypasses application boundary" in error
                            for error in report["errors"]))

    def test_workflow_policy_cannot_depend_on_integration_adapters(self):
        (self.root / "alpha_research/workflows").mkdir()
        (self.root / "alpha_research/workflows/__init__.py").write_text("", encoding="utf-8")
        (self.root / "alpha_research/workflows/regular").mkdir()
        (self.root / "alpha_research/workflows/regular/__init__.py").write_text("", encoding="utf-8")
        (self.root / "alpha_research/workflows/regular/scope.py").write_text(
            "from alpha_research.integrations.brain.gateway import GatewayError\n",
            encoding="utf-8",
        )
        (self.root / "alpha_research/integrations").mkdir()
        (self.root / "alpha_research/integrations/__init__.py").write_text("", encoding="utf-8")
        (self.root / "alpha_research/integrations/brain").mkdir()
        (self.root / "alpha_research/integrations/brain/__init__.py").write_text("", encoding="utf-8")
        (self.root / "alpha_research/integrations/brain/gateway.py").write_text(
            "class GatewayError(Exception): pass\n", encoding="utf-8"
        )
        with patch.object(AUDIT, "ROOT", self.root):
            report = AUDIT.scan()
        self.assertTrue(any("workflow depends on a concrete integration adapter" in error
                            for error in report["errors"]))

    def test_workbench_adapter_cannot_import_workflow_implementation(self):
        (self.root / "workbench/application").mkdir()
        (self.root / "workbench/application/__init__.py").write_text("", encoding="utf-8")
        (self.root / "workbench/application/commands.py").write_text(
            "from alpha_research.workflows.regular import workflow\n",
            encoding="utf-8",
        )
        (self.root / "alpha_research/workflows").mkdir()
        (self.root / "alpha_research/workflows/__init__.py").write_text("", encoding="utf-8")
        (self.root / "alpha_research/workflows/regular").mkdir()
        (self.root / "alpha_research/workflows/regular/__init__.py").write_text("", encoding="utf-8")
        (self.root / "alpha_research/workflows/regular/workflow.py").write_text(
            "", encoding="utf-8"
        )
        with patch.object(AUDIT, "ROOT", self.root):
            report = AUDIT.scan()
        self.assertTrue(any("Workbench adapter bypasses application boundary" in error
                            for error in report["errors"]))

    def test_layer_rules_do_not_match_similarly_prefixed_packages(self):
        (self.root / "workbench/application").mkdir()
        (self.root / "workbench/application/__init__.py").write_text("", encoding="utf-8")
        (self.root / "workbench/application/commands.py").write_text(
            "from alpha_research.workflows_extra import handler\n",
            encoding="utf-8",
        )
        (self.root / "alpha_research/workflows_extra").mkdir()
        (self.root / "alpha_research/workflows_extra/__init__.py").write_text(
            "handler = object()\n", encoding="utf-8"
        )
        with patch.object(AUDIT, "ROOT", self.root):
            report = AUDIT.scan()
        self.assertFalse(any(
            "Workbench adapter bypasses application boundary" in error
            for error in report["errors"]
        ))

    def test_knowledge_domain_cannot_depend_on_concrete_model_adapters(self):
        (self.root / "alpha_research/knowledge").mkdir()
        (self.root / "alpha_research/knowledge/__init__.py").write_text("", encoding="utf-8")
        (self.root / "alpha_research/knowledge/packs.py").write_text(
            "from alpha_research.integrations.model import evidence\n",
            encoding="utf-8",
        )
        (self.root / "alpha_research/integrations").mkdir()
        (self.root / "alpha_research/integrations/__init__.py").write_text("", encoding="utf-8")
        (self.root / "alpha_research/integrations/model").mkdir()
        (self.root / "alpha_research/integrations/model/__init__.py").write_text("", encoding="utf-8")
        (self.root / "alpha_research/integrations/model/evidence.py").write_text(
            "", encoding="utf-8"
        )
        with patch.object(AUDIT, "ROOT", self.root):
            report = AUDIT.scan()
        self.assertTrue(any("knowledge domain depends on a concrete integration" in error
                            for error in report["errors"]))

    def test_scan_reports_dynamic_imports_and_deep_private_chains(self):
        (self.root / "alpha_research/a.py").write_text(
            "import importlib\n"
            "from importlib import import_module as load_module\n"
            "from builtins import __import__ as dynamic_import\n"
            "def load_attribute(name): return importlib.import_module(name)\n"
            "def load_alias(name): return load_module(name)\n"
            "def load_builtin(name): return dynamic_import(name)\n"
            "def inspect(obj): return obj._runtime.client.session.request()\n",
            encoding="utf-8",
        )
        with patch.object(AUDIT, "ROOT", self.root):
            report = AUDIT.scan()
        diagnostics = report["diagnostics"]
        self.assertEqual(len(diagnostics["dynamic_import_calls"]), 3)
        self.assertEqual(
            {row["call"] for row in diagnostics["dynamic_import_calls"]},
            {"importlib.import_module", "load_module", "dynamic_import"},
        )
        self.assertTrue(diagnostics["deep_or_private_attribute_chains"])

    def test_property_accessors_and_protocol_stubs_are_not_duplicate_implementations(self):
        (self.root / "alpha_research/a.py").write_text(
            "class Gateway:\n"
            "    @property\n"
            "    def alpha_lookup(self): return self._alpha_lookup\n"
            "    @alpha_lookup.setter\n"
            "    def alpha_lookup(self, value): self._alpha_lookup = value\n"
            "class Port:\n"
            "    def request(self): ...\n"
            "    def execute(self): ...\n",
            encoding="utf-8",
        )
        with patch.object(AUDIT, "ROOT", self.root):
            report = AUDIT.scan()
        diagnostics = report["diagnostics"]
        self.assertFalse(any(
            row["module"] == "alpha_research.a.Gateway" and row["name"] == "alpha_lookup"
            for row in diagnostics["duplicate_definitions_in_scope"]
        ))
        self.assertFalse(any(
            any(item["module"] == "alpha_research.a" and item["function"] in {"request", "execute"}
                for item in group["functions"])
            for group in diagnostics["identical_function_body_groups"]
        ))


if __name__ == "__main__":
    unittest.main()
