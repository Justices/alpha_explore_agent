"""Domain aggregate ownership and compatibility exports for native workflows."""
import unittest

from alpha_research.domain.optimization import (
    CandidateBranch as DomainCandidateBranch,
    OptimizationRun as DomainOptimizationRun,
    SourceIdentity as DomainSourceIdentity,
    source_properties_digest,
)
from alpha_research.domain.super_run import SuperRun as DomainSuperRun
from alpha_research.workflows.optimization.aggregate import (
    CandidateBranch,
    OptimizationRun,
    SourceIdentity,
)
from alpha_research.workflows.optimization.contracts import (
    _source_properties_digest,
)
from alpha_research.workflows.super_alpha.aggregate import SuperRun


class NativeAggregateOwnershipTests(unittest.TestCase):
    def test_workflow_aggregate_modules_are_compatibility_exports(self):
        self.assertIs(SuperRun, DomainSuperRun)
        self.assertIs(CandidateBranch, DomainCandidateBranch)
        self.assertIs(OptimizationRun, DomainOptimizationRun)
        self.assertIs(SourceIdentity, DomainSourceIdentity)
        self.assertEqual(DomainSuperRun.__module__, "alpha_research.domain.super_run")
        self.assertEqual(
            DomainOptimizationRun.__module__, "alpha_research.domain.optimization"
        )

    def test_optimization_source_digest_is_domain_owned_and_compatible(self):
        details = {
            "id": "A-1",
            "type": "REGULAR",
            "settings": {"region": "USA", "delay": 1, "universe": "TOP3000"},
            "regular": {"code": "rank(close)"},
            "sharpe": 1.5,
        }
        self.assertEqual(
            source_properties_digest(details),
            _source_properties_digest(details),
        )

    def test_state_persistence_does_not_import_workflow_aggregate_types(self):
        from pathlib import Path

        root = Path(__file__).resolve().parents[1] / "alpha_research" / "state"
        for relative in ("tasks.py", "batches.py", "simulations.py", "reviews.py"):
            source = (root / "postgresql" / relative).read_text(encoding="utf-8")
            self.assertNotIn("alpha_research.workflows", source)


if __name__ == "__main__":
    unittest.main()
