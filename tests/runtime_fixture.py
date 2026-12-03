"""Assembly fixture for existing account-runtime cases; no external transport."""

from pathlib import Path
from types import SimpleNamespace
from contextlib import contextmanager
from unittest.mock import Mock, patch

from alpha_research.integrations.brain.runtime.account import BrainAccountRuntime
from alpha_research.integrations.brain.runtime.bindings import TaskCapacityBinding
from alpha_research.simulation.ports import CaseBinding
from alpha_research.state.store import StopSignals


class RuntimeFixture:
    def __init__(self, state_root, *, client, poll_timeout=1200, snapshot_root=None):
        state = Path(state_root).resolve()
        self.account = BrainAccountRuntime(
            state, client=client, poll_timeout=poll_timeout, snapshot_root=snapshot_root
        )
        self.account.allocator.acquire("fixture-task", 8, timeout=0)
        binding = TaskCapacityBinding(
            state, state, 8, "fixture-task", "fixture-launch", self.account.runtime_id
        )
        self.task = self.account.open_task(binding, stop_signals=StopSignals(state))
        self.binding = None

    def bind_case(self, case_key, run_id):
        self.binding = CaseBinding(case_key, run_id)
        return self.services

    @property
    def services(self):
        return self.task.case(self.binding)

    def dispatch(self, command, params):
        binding = CaseBinding.from_params(params) or self.binding
        return self.task.dispatch(
            command, {**params, **(binding.parameters if binding else {})}
        )

    def enqueue(self, request, paths, progress):
        services = self.task.case(CaseBinding.from_params(request))
        return self.task.jobs.enqueue(
            services.submission.collector, request, paths, progress
        )

    def close(self):
        self.account.close()


def query_resources(runtime):
    return SimpleNamespace(runtime=runtime, close=runtime.close)


@contextmanager
def admitted_cli_runtime():
    """Supply only local account resources to the existing CLI execution cases."""
    @contextmanager
    def service(root, *, credentials=None):
        account = BrainAccountRuntime(Path(root) / "state",
            client=Mock(catalog_account="fixture-account"), snapshot_root=Path(root) / "knowledge")
        try:
            yield SimpleNamespace(account=account, attach_task_control=lambda control: None)
        finally:
            account.close()

    with patch("alpha_research.application.standalone.running_service", service), patch(
            "alpha_research.application.task_configuration.inspect_live_model_roles",
            return_value={"status": "READY_LOCAL", "profile_sha256": "fixture-profile", "roles": {}}):
        yield
