"""Assembly fixture for existing account-runtime cases; no external transport."""

from pathlib import Path
from types import SimpleNamespace
from contextlib import contextmanager
from unittest.mock import Mock, patch

from alpha_research.integrations.brain.runtime.account import BrainAccountRuntime
from alpha_research.integrations.brain.runtime.bindings import TaskCapacityBinding
from alpha_research.simulation.ports import CaseBinding
from alpha_research.state.store import StopSignals
from alpha_research.integrations.brain.client import BrainHttpClient
from alpha_research.state.launch_lifecycle import (
    LAUNCH_ID_ENV,
    LAUNCH_ROOT_ENV,
    LaunchExecution,
)
from contextlib import redirect_stdout
from io import StringIO
import json
import subprocess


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

    def prepare_catalog(self, command, params):
        """Advance synthetic catalog setup before restoring the fixture admission."""
        self.account.allocator.release("fixture-task")
        try:
            self.account.catalog_maintenance.pull(command, params)
        finally:
            self.account.allocator.acquire("fixture-task", 8, timeout=0)
        return self.dispatch(command, params)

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
    def service(root, *, credentials=None, task_admission=None):
        account = BrainAccountRuntime(
            Path(root) / "state",
            client=Mock(catalog_account="fixture-account"),
            snapshot_root=Path(root) / "knowledge",
        )
        try:
            yield SimpleNamespace(
                account=account, attach_task_control=lambda control: None
            )
        finally:
            account.close()

    def ready(config, registry_path, *, lead, executor):
        from alpha_research.application.model_setup import prepare_registered_model_runtime
        from alpha_research.state.fingerprint import fingerprint_json
        configured = prepare_registered_model_runtime(config,
            {"research_lead": lead, "research_executor": executor}, registry_path)
        return {"status": "READY_LOCAL", "roles": {},
                "profile_sha256": fingerprint_json(configured["model"])}

    with (
        patch("alpha_research.application.runtime_host.running_service", service),
        patch(
            "alpha_research.application.task_configuration.inspect_live_model_roles",
            side_effect=ready,
        ),
    ):
        yield


@contextmanager
def workbench_runtime():
    """Use shared account ownership in the existing Workbench HTTP fixtures."""
    credentials_used = []

    @contextmanager
    def service(root, *, credentials=None, task_admission=None):
        client = BrainHttpClient(credentials=credentials)
        credentials_used.append(client._auth())
        account = BrainAccountRuntime(
            Path(root) / "state", client=client, snapshot_root=Path(root) / "knowledge"
        )
        try:
            yield SimpleNamespace(
                account=account, attach_task_control=lambda control: None
            )
        finally:
            account.close()

    with (
        patch("alpha_research.application.runtime_host.running_service", service),
        patch(
            "workbench.platform.catalog.PlatformCatalog.validate_request",
            return_value=None,
        ),
    ):
        yield credentials_used


def complete_workbench_child(command, options, payload):
    """Publish the actual lifecycle receipt for an existing fake child transport."""
    environment = options["env"]
    root, launch_id = environment[LAUNCH_ROOT_ENV], environment[LAUNCH_ID_ENV]
    output = StringIO()

    def main():
        print(json.dumps(payload))
        return 0

    with redirect_stdout(output):
        code = LaunchExecution(root, launch_id).run(main)
    return subprocess.CompletedProcess(command, code, output.getvalue())


def controlled_execution_resources(root, config, gateway, model):
    """Migrate control-entry fixtures onto the existing managed resource owners."""
    from uuid import uuid4
    from alpha_research.application.execution_resources import ExecutionResources
    from alpha_research.orchestration.tasks.repository import TaskRepository
    from alpha_research.state.workspaces import WorkspaceBinding, WorkspaceRegistry

    root = Path(root).resolve()
    task_id = uuid4().hex
    binding = WorkspaceBinding(root, task_id, layout="shared",
        research_id="regular:campaign:" + "a" * 32,
        references=("runs", "state/research_v1_1/campaign_runs"))
    WorkspaceRegistry(root).bind(binding)
    admitted = {"task_id": task_id, "launch_id": uuid4().hex,
                "runtime_id": uuid4().hex, "status": "running", "slots": 1}
    TaskRepository(root).save(admitted)
    resources = ExecutionResources(root, StopSignals(root / "state"),
        identity=(root, task_id), execution_lock=binding.execution_lock)
    resources.binding, resources.admitted = binding, admitted
    resources.config, resources.gateway, resources.model = config, gateway, model
    return resources
