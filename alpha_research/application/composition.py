"""Construct one execution graph while its workspace lease is held."""

import json
import os
import sys
from pathlib import Path

from alpha_research.agents.registry import ModelRegistryError, load_role_profile
from alpha_research.application.execution_resources import ExecutionResources
from alpha_research.application.model_setup import prepare_registered_model_runtime
from alpha_research.config import is_default_config_path, load_config
from alpha_research.state.paths import expand_path
from alpha_research.state.store import StopSignals
from alpha_research.state.task_workspace import task_stop_flag
from alpha_research.application.regular_composition import build_regular_batch_runner
from alpha_research.application.task_configuration import TaskConfiguration
from alpha_research.orchestration.tasks.repository import TaskRepository


class ResearchSetupError(ValueError):
    """The requested execution cannot be assembled."""


class ResearchCompositionRoot:
    def __init__(self, dependencies):
        self.dependencies = dependencies

    def open(
        self,
        args,
        root,
        identity,
        registry_path,
        registry_assignments,
        *,
        environment=None,
    ):
        root = Path(root).resolve()
        stop_signals = StopSignals(root / "state")
        if identity:
            shared, task_id = identity
            stop_signals.global_flag = shared / "state" / "stop.flag"
            stop_signals.launch_flag = task_stop_flag(shared, task_id)
        recovering_campaign = args.command == "run-campaign" and bool(
            getattr(args, "resume_campaign", None)
        )
        if (
            stop_signals.exists()
            and not recovering_campaign
            and args.command
            not in {
                "recover",
                "recover-research",
                "recover-workflow",
                "recover-task",
                "sync-backtest-cache",
                "tag-alpha",
            }
        ):
            raise ResearchSetupError(
                "research is stopped; no new platform work will start"
            )
        execution_lock = (
            TaskRepository(identity[0]).execution_lock(identity[1])
            if identity
            else None
        )
        resources = ExecutionResources(
            root, stop_signals, identity=identity, execution_lock=execution_lock
        )
        resources.acquire()
        try:
            if identity:
                shared, task_id = identity
                binding_environment = os.environ if environment is None else environment
                admitted = TaskRepository(shared).load(task_id)
                if (
                    admitted["status"] not in {"running", "recovering"}
                    or admitted["launch_id"]
                    != binding_environment.get("ALPHA_RESEARCH_TASK_LAUNCH_ID")
                    or admitted["task_id"]
                    != binding_environment.get("ALPHA_RESEARCH_TASK_ID")
                    or str(admitted["slots"])
                    != binding_environment.get("ALPHA_SIMULATION_SLOTS")
                ):
                    raise ResearchSetupError(
                        "execution does not have the current full task admission"
                    )
                TaskConfiguration(root=shared, arguments=()).verify(
                    TaskRepository(shared).configuration(task_id), admitted
                )
            self._assemble(
                resources, args, registry_path, registry_assignments, environment
            )
        except BaseException as exc:
            try:
                resources.close()
            except Exception as cleanup:
                exc.add_note("partial setup cleanup failed: " + type(cleanup).__name__)
            raise
        return resources

    def _assemble(
        self, resources, args, registry_path, registry_assignments, environment
    ):
        root = resources.root
        config_path = args.config or root / "config" / "nastu_quant.json"
        cfg = load_config(
            config_path,
            initialize=(
                args.config is None or is_default_config_path(config_path, root)
            ),
        )
        model_free = args.command in {
            "plan-regular",
            "plan-optimization",
            "plan-super",
            "recover-research",
            "sync-backtest-cache",
            "tag-alpha",
        } or (
            args.command in {"recover-workflow", "recover-task"}
            and args.workflow != "regular"
        )
        if not model_free:
            if registry_assignments:
                cfg = prepare_registered_model_runtime(
                    cfg, registry_assignments, registry_path
                )
            else:
                cfg["model"] = load_role_profile(cfg)
                if cfg["model"].get("provider") == "role_router":
                    raise ModelRegistryError(
                        "select registered roles with --lead <id> --executor <id>"
                    )
            resources.model = self.dependencies.model_client_factory(cfg["model"])
        resources.config = cfg
        # A private environment snapshot belongs to this transport. Preparing
        # another execution must not redirect an already-assembled gateway.
        environ = dict(os.environ if environment is None else environment)
        environ["NASTU_QUANT_STATE_DIR"] = str(root / "state")
        credential_env = (cfg.get("auth") or {}).get(
            "credential_env", "BRAIN_CREDENTIALS_FILE"
        )
        if not environ.get("BRAIN_CREDENTIALS_FILE") and credential_env:
            configured = environ.get(credential_env)
            if configured:
                environ["BRAIN_CREDENTIALS_FILE"] = str(
                    expand_path(configured).resolve()
                )
        credentials = None
        if getattr(args, "brain_credentials_stdin", False):
            try:
                credentials = json.loads(sys.stdin.readline(16385))
                if not isinstance(credentials, dict):
                    raise ValueError("credentials must be an object")
            except (OSError, ValueError) as exc:
                raise ResearchSetupError(
                    "BRAIN credentials input is unavailable or invalid"
                ) from exc
        resources.gateway = self.dependencies.gateway_factory(
            credentials=credentials, environ=environ
        )
        if not model_free and args.command not in {"run-super", "run-optimization"}:
            resources.agent = build_regular_batch_runner(
                resources.gateway,
                resources.model,
                cfg,
                root / "runs",
                stop_flag=resources.stop_signals,
                simulation_slots=getattr(args, "simulation_slots", None),
            )
