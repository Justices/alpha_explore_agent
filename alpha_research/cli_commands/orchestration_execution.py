"""Task creation, isolated mock execution and handoff command adapters."""

import json

from alpha_research.state.paths import default_state_root
from alpha_research.state.writer_lock import SingleWriterLock
from alpha_research.errors import ResearchControlError
from alpha_research.application.research_requests import regular_scope
from alpha_research.application.research_requests import scope_constraint
from alpha_research.orchestration.contracts.proposal import persist_execution_proposal
from alpha_research.orchestration.authorization.identity import (
    persist_execution_identity,
)
from alpha_research.orchestration.authorization.identity import (
    inspect_domain_research_handoff,
)
from alpha_research.orchestration.execution.prepared import build_prepared_mock_adapter
from alpha_research.application.control.mock import build_domain_mock_adapter
from alpha_research.application.control.mock import mock_domain_boundary
from alpha_research.state.mock_workspace import claim_mock_workspace
from alpha_research.state.mock_workspace import inspect_mock_workspace
from alpha_research.application.control.preparation import OfflineResearchPreparation
from alpha_research.orchestration.recovery.preflight import (
    inspect_task_recovery_preflight,
)


def run_execution_command(
    args, root, registry_path, cfg, config_source, effective, policy, orchestrator
):
    with SingleWriterLock(root / "state" / "agent.lock"):
        runner = orchestrator
        if args.command == "orchestration-prepare":
            request = {"objective": args.objective}
            if args.workflow == "regular":
                if args.alpha_id:
                    raise ResearchControlError("Alpha ID applies only to optimization")
                scope = regular_scope(args, cfg)
                if not scope["region"]:
                    raise ResearchControlError("Region is required")
                if scope["delay"] not in (None, 1):
                    raise ResearchControlError("Regular Campaign requires Delay 1")
                request.update(scope)
                request["delay"] = 1
                request["ppa_profile"] = args.ppa
            else:
                if args.dataset or args.category or args.ppa:
                    raise ResearchControlError(
                        "Dataset, Category and PPA apply only to Regular"
                    )
                fixed_scope = cfg.get("scope") or {}
                request["region"] = scope_constraint(
                    args.region, fixed_scope.get("region"), "Region"
                )
                request["delay"] = scope_constraint(
                    args.delay, fixed_scope.get("delay"), "Delay"
                )
                # A Simulation receipt cannot expand an unset scope.
                # Pin the Universe here, not during later staging.
                request["universe"] = scope_constraint(
                    args.universe, fixed_scope.get("universe"), "Universe"
                )
                if not request["region"]:
                    raise ResearchControlError("Region is required")
                if args.workflow == "optimization":
                    if not args.alpha_id:
                        raise ResearchControlError("optimization requires Alpha ID")
                    request["alpha_id"] = args.alpha_id
                elif args.alpha_id:
                    raise ResearchControlError("Alpha ID applies only to optimization")
            task = runner.create(args.workflow, request, budget=1)
            proposal = persist_execution_proposal(runner, task["task_id"])
            identity = persist_execution_identity(
                runner, task["task_id"], effective, policy
            )
            result = {
                "status": "PREPARED_NOT_AUTHORIZED",
                "config_source": config_source,
                "task_id": task["task_id"],
                "proposal_sha256": proposal["proposal_sha256"],
                "identity_sha256": identity["identity_sha256"],
                "model_call_authorized": False,
                "brain_invoked": False,
            }
        elif args.command == "orchestration-run":
            from alpha_research.orchestration.authorization.identity import (
                inspect_execution_identity,
            )
            from alpha_research.orchestration.contracts.proposal import (
                inspect_execution_proposal,
            )

            task = runner.load(args.task_id)
            if task["status"] != "CREATED":
                raise ResearchControlError(
                    "synthetic run requires a CREATED task; never replay existing execution"
                )
            inspect_execution_proposal(runner, args.task_id)
            inspect_execution_identity(runner, args.task_id, effective, policy)
            adapter = build_prepared_mock_adapter(task["workflow"], task["request"])
            result = runner.execute(args.task_id, adapter=adapter)
            result = {
                "status": result["status"],
                "task_id": result["task_id"],
                "mode": "synthetic_fixture",
                "domain_dispatch_invoked": False,
                "model_invoked": False,
                "brain_invoked": False,
                "task": result,
            }
        elif args.command == "orchestration-research-prepare":
            from alpha_research.orchestration.authorization.identity import (
                inspect_execution_identity,
            )
            from alpha_research.orchestration.contracts.proposal import (
                inspect_execution_proposal,
            )

            if root == default_state_root().resolve():
                raise ResearchControlError(
                    "research preparation mock requires a dedicated non-default --state-root"
                )
            task = runner.load(args.task_id)
            if task["status"] != "CREATED":
                raise ResearchControlError(
                    "research preparation requires a CREATED Task; no replay"
                )
            inspect_execution_proposal(runner, args.task_id)
            inspect_execution_identity(runner, args.task_id, effective, policy)
            stop = root / "state" / "stop.flag"
            if stop.exists() or stop.is_symlink():
                raise ResearchControlError(
                    "research preparation blocked by stop signal"
                )
            inspect_mock_workspace(root)
            claim_mock_workspace(root)
            result = OfflineResearchPreparation(runner).prepare(args.task_id)
        elif args.command == "orchestration-domain-mock":
            from alpha_research.orchestration.authorization.identity import (
                inspect_execution_identity,
            )
            from alpha_research.orchestration.contracts.proposal import (
                inspect_execution_proposal,
            )

            task = runner.load(args.task_id)
            if task["status"] != "CREATED":
                raise ResearchControlError(
                    "domain mock requires a fresh CREATED task; no replay"
                )
            inspect_execution_proposal(runner, args.task_id)
            inspect_execution_identity(runner, args.task_id, effective, policy)
            # A domain mock may NEVER take over the default research root.
            # Require a separately supplied --state-root for isolation.
            if root == default_state_root().resolve():
                raise ResearchControlError(
                    "domain mock requires a dedicated non-default --state-root"
                )
            # Validate the workspace before any domain evidence can be written.
            # The marker is permanent and never grants production authority.
            inspect_mock_workspace(root)
            claim_mock_workspace(root)
            adapter, mock_gateway, mock_agent = build_domain_mock_adapter(
                root, task, fault=args.fault
            )
            with mock_domain_boundary(task["request"]["region"]):
                completed = runner.execute(args.task_id, adapter=adapter)
            result = {
                "task_id": completed["task_id"],
                "status": completed["status"],
                "mode": "offline_domain_mock",
                "workflow": completed["workflow"],
                "gateway_calls": mock_gateway.calls,
                "mock_simulation_attempts": (
                    mock_gateway.calls.count("simulate_super")
                    if task["workflow"] != "regular"
                    else mock_gateway.calls.count("simulate_batch")
                ),
                "model_provider_invoked": False,
                "brain_provider_invoked": False,
                "execution": completed,
            }
        elif args.command == "orchestration-handoff":
            result = inspect_domain_research_handoff(
                runner, args.task_id, effective, policy
            )
        else:
            result = inspect_task_recovery_preflight(
                runner, args.task_id, effective, policy
            )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0
