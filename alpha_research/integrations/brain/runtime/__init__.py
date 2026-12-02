"""Composition root for BRAIN catalog, simulation and audit capabilities."""
from datetime import timedelta
import time

import os
from pathlib import Path
from alpha_research.state.paths import CATALOG_SNAPSHOT_ROOT, default_state_root, expand_path
from alpha_research.state.store import StopSignals, atomic_write_json, file_sha256, read_json
from alpha_research.integrations.brain.client import BrainHttpClient
from alpha_research.integrations.brain.common import PlatformError, ManualCatalogRequired
from alpha_research.integrations.brain.runtime.core import RuntimeCoreMixin
from alpha_research.integrations.brain.runtime.catalog import CatalogMixin
from alpha_research.integrations.brain.runtime.simulation import SimulationMixin
from alpha_research.integrations.brain.runtime.jobs import SimulationJobsMixin
from alpha_research.integrations.brain.runtime.history import SimulationHistoryMixin
from alpha_research.integrations.brain.runtime.audit import AuditMixin


class PlatformRuntime(RuntimeCoreMixin, CatalogMixin, SimulationJobsMixin,
                      SimulationHistoryMixin, SimulationMixin, AuditMixin):
    """One account-scoped platform runtime with explicit catalog, simulation and audit services."""
    BATCH_LIMIT = 8
    SLOT_LIMIT = 8
    CATALOG_MAX_AGE = timedelta(days=7)
    ALPHA_HISTORY_CAP = 1000

    def __init__(self, state_root=None, *, client=None, poll_timeout=1200):
        self.state_root = Path(state_root or os.environ.get("NASTU_QUANT_STATE_DIR")
                               or default_state_root() / "state").resolve()
        self.root = self.state_root / "platform"
        self.client = client or BrainHttpClient()
        self._owns_client = True
        self.poll_timeout = poll_timeout
        self.case_key = self.run_id = self.case_root = self.run_root = None
        self._local_self_results = {}
        self._recent_alpha_details = {}
        self._prefilter_batch = None
        self._prefilter_cache = {}
        self._snapshot_root = CATALOG_SNAPSHOT_ROOT
        self._account_namespaces = {}
        self._simulation_executor = None
        self._owns_executor = True
        self._stop_signals = StopSignals(self.state_root)
        self._shared_state = self.state_root
        self._slot_allocation = self.SLOT_LIMIT
        self._simulation_jobs = {}
        self.manual_catalog_only = False


    def new_simulation_worker(self):
        """Create an isolated case context sharing this runtime's HTTP client."""
        return PlatformRuntime(self.state_root, client=self.client, poll_timeout=self.poll_timeout)



__all__ = [
    "PlatformRuntime", "PlatformError", "ManualCatalogRequired",
    "BrainHttpClient",
]
