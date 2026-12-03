from alpha_research.application.workflow_composition import build_workflow_recovery

"""Route an admitted command through its existing execution resources."""
import json

from alpha_research.workflows.regular.case_runner import CaseRunner
from alpha_research.orchestration.engine import MainOrchestrator
from alpha_research.orchestration.recovery import RecoveryCoordinator
from alpha_research.application.runtime_context import CliRuntimeContext
from alpha_research.orchestration.execution.dispatch import (
    COMMANDS as RESEARCH_COMMANDS,
)
from alpha_research.orchestration.execution import dispatch as research_dispatch_module
from alpha_research.state.task_workspace import task_identity


class ResearchCommandExecutor:
    """Route an already-open execution; never acquire or close shared resources."""

    def execute(self, args, resources):
        root = resources.root
        cfg = resources.config
        model = resources.model
        gateway = resources.gateway
        agent = resources.agent
        lock = resources.lock
        identity = getattr(resources, "identity", None) or task_identity(root)
        runtime = CliRuntimeContext.from_active_cli(
            root,
            cfg,
            gateway,
            model,
            agent,
            lock,
            stop_signals=resources.stop_signals,
            simulation_slots=getattr(args, "simulation_slots", None),
            identity=identity,
        )
        control_root = identity[0] if identity else root
        if args.command == "sync-backtest-cache":
            print(json.dumps(gateway.call("sync_backtest_cache"), ensure_ascii=False))
            return 0
        if args.command == "tag-alpha":
            result = gateway.call(
                "tag_alpha",
                alpha_id=args.alpha_id,
                apply=args.apply,
                diagnostic=args.diagnostic,
            )
            print(json.dumps(result, ensure_ascii=False))
            return 0
        if args.command == "recover-workflow":
            result = RecoveryCoordinator(
                root,
                simulation_recover=build_workflow_recovery(gateway, root, cfg).recover,
            ).recover(
                args.target,
                gateway=gateway,
                agent=agent,
                config=cfg,
                expected_workflow=args.workflow,
            )
            print(json.dumps(result, ensure_ascii=False))
            return 0
        if args.command == "recover-task":
            result = RecoveryCoordinator(
                root,
                simulation_recover=build_workflow_recovery(gateway, root, cfg).recover,
            ).recover_task(
                MainOrchestrator(control_root),
                args.task_id,
                gateway=gateway,
                agent=agent,
                config=cfg,
                expected_workflow=args.workflow,
            )
            print(json.dumps(result, ensure_ascii=False))
            return 0
        if args.command == "orchestration-local-pilot-regular":
            from alpha_research.orchestration.execution.pilot import (
                run_local_regular_pilot,
            )

            result = run_local_regular_pilot(
                control_root,
                runtime,
                args.task_id,
                model_config=cfg["model"],
                governance_policy=cfg["model_governance"],
            )
            print(json.dumps(result, ensure_ascii=False))
            return 0 if result.get("status") == "COMPLETED" else 2
        if args.command in RESEARCH_COMMANDS:
            result = runtime.dispatch(
                args.command, args, dispatcher=research_dispatch_module.dispatch
            )
            print(json.dumps(result, ensure_ascii=False))
            return 0
        if args.command == "run-once":
            result = agent.execute(
                args.objective,
                dataset_id=args.dataset,
                diagnosis_id=args.diagnosis_id,
                remedy_id=args.remedy_id,
                allow_remedy_round_overrun=args.allow_remedy_round_overrun,
            )
        elif args.command == "run":
            result = CaseRunner(
                batches=agent,
                decisions=agent.decisions,
                campaigns=agent.preparation.campaigns,
                stop_flag=agent.stop_flag,
            ).run_case(
                args.objective,
                args.max_batches,
                dataset_id=args.dataset,
                diagnosis_id=args.diagnosis_id,
                remedy_id=args.remedy_id,
                allow_remedy_round_overrun=args.allow_remedy_round_overrun,
            )
        else:
            result = RecoveryCoordinator(
                root,
                simulation_recover=build_workflow_recovery(gateway, root, cfg).recover,
            ).recover(args.batch_dir, gateway=gateway, agent=agent, config=cfg)
        if args.command == "run":
            print(json.dumps(result, ensure_ascii=False))
        else:
            summary = {
                "status": "BATCH_EVALUATED",
                "dataset_id": result["dataset_id"],
                "alpha_ids": result["alpha_ids"],
                "candidate_status": result["candidate_status"],
            }
            ppa = {
                alpha_id: verdict["ppa_eligibility"]
                for alpha_id, verdict in result.get("gate", {}).items()
                if "ppa_eligibility" in verdict
            }
            if ppa:
                summary["ppa_eligibility"] = ppa
            print(json.dumps(summary, ensure_ascii=False))
        return 0
