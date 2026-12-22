"""Distribution observations are checkpointed with the complete immutable report."""
import unittest

from alpha_research.workflows.regular.canary.distribution import distribution_manifest, audit_distribution
from tests.postgresql_instance import regression_cluster, offline_checkpoints


class DistributionCase(unittest.TestCase):
    def setUp(self):
        self.journal = self.enterContext(offline_checkpoints(*regression_cluster()))
        self.plan_id = "experiment"
        self.records = {}
        self.manifest = None

    def _export(self, *, claims=None, universe=None, signal=None, weights=None):
        universe = universe if universe is not None else [
            ["2026-11-20", "A", "Tech"], ["2026-11-20", "B", "Tech"],
            ["2026-11-20", "C", "Health"], ["2026-11-23", "A", "Tech"],
            ["2026-11-23", "B", "Tech"], ["2026-11-23", "C", "Health"],
        ]
        signal = signal if signal is not None else [
            ["2026-11-20", "A", "1"], ["2026-11-20", "B", ""],
            ["2026-11-20", "C", "4"], ["2026-11-23", "A", "2"],
            ["2026-11-23", "B", ""], ["2026-11-23", "C", "4"],
        ]
        weights = weights if weights is not None else [
            ["2026-11-20", "A", "0.5"], ["2026-11-20", "B", "0.2"],
            ["2026-11-20", "C", "-0.3"], ["2026-11-23", "A", "0.2"],
            ["2026-11-23", "B", "0.2"], ["2026-11-23", "C", "-0.6"],
        ]
        self.records = {"universe": universe, "signal": signal, "weights": weights}
        self.sources = dict.fromkeys(self.records,"synthetic observation")
        self.manifest = distribution_manifest(self.plan_id,"TESTALPHA",self.records,self.sources,claims=claims or {
            "universe_complete":True,"signal_exhaustive":True,"weights_exhaustive":True})

    def _audit(self):
        return audit_distribution(self.journal,self.plan_id,"TESTALPHA",self.records,self.manifest)

    def stored(self):
        return self.journal.read("distribution:"+self.plan_id)
