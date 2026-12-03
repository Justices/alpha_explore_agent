"""Resource owner for a model-free platform query process."""

from dataclasses import dataclass
import os
from pathlib import Path

from alpha_research.integrations.brain.client import BrainHttpClient
from alpha_research.integrations.brain.runtime.account import BrainAccountRuntime
from alpha_research.integrations.brain.runtime.bindings import TaskCapacityBinding
from alpha_research.state.paths import default_state_root
from alpha_research.state.store import StopSignals


@dataclass
class PlatformQueryResources:
    account: BrainAccountRuntime
    runtime: object

    def close(self):
        self.account.close()


def build_platform_query(*, credentials=None, state_root=None):
    state = Path(
        state_root
        or os.environ.get("NASTU_QUANT_STATE_DIR")
        or default_state_root() / "state"
    ).resolve()
    client = BrainHttpClient(credentials=credentials)
    account = None
    try:
        account = BrainAccountRuntime(state, client=client)
        binding = TaskCapacityBinding(state, state, 0, None, None, account.runtime_id)
        runtime = account.open_task(binding, stop_signals=StopSignals(state))
        return PlatformQueryResources(account, runtime)
    except BaseException:
        if account is not None:
            account.close()
        else:
            client.close()
        raise
