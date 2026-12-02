"""Run an admitted command and release its provider and process lock."""
import json
import sys

from alpha_research.workflows.regular.scope import ScopeDiscoveryError
from alpha_research.orchestration.engine import MainOrchestrator
from alpha_research.orchestration.recovery import RecoveryCoordinator
from alpha_research.application.runtime_context import CliRuntimeContext
from alpha_research.orchestration.execution.dispatch import COMMANDS as RESEARCH_COMMANDS
from alpha_research.progress import write_progress
from alpha_research.orchestration.execution import dispatch as research_dispatch_module


def execute_research_command(args, root, session):
    cfg = session["config"]
    model = session["model"]
    gateway = session["gateway"]
    agent = session["agent"]
    stop_signals = session["stop_signals"]
    lock = session["lock"]
    try:
        write_progress("正在启动 BRAIN 连接")
        gateway.start()
        runtime = CliRuntimeContext.from_active_cli(
            root, cfg, gateway, model, agent, lock)
        if args.command == "sync-backtest-cache":
            print(json.dumps(gateway.call("sync_backtest_cache"), ensure_ascii=False))
            return 0
        if args.command == "tag-alpha":
            result = gateway.call("tag_alpha", alpha_id=args.alpha_id,
                                  apply=args.apply, diagnostic=args.diagnostic)
            print(json.dumps(result, ensure_ascii=False))
            return 0
        if args.command == "recover-workflow":
            result = RecoveryCoordinator(root).recover(
                args.target, gateway=gateway, agent=agent, config=cfg,
                expected_workflow=args.workflow)
            print(json.dumps(result, ensure_ascii=False))
            return 0
        if args.command == "recover-task":
            result = RecoveryCoordinator(root).recover_task(
                MainOrchestrator(root), args.task_id, gateway=gateway,
                agent=agent, config=cfg, expected_workflow=args.workflow)
            print(json.dumps(result, ensure_ascii=False))
            return 0
        if args.command == "orchestration-local-pilot-regular":
            from alpha_research.orchestration.execution.pilot import run_local_regular_pilot
            result = run_local_regular_pilot(
                root, runtime, args.task_id,
                model_config=cfg["model"],
                governance_policy=cfg["model_governance"])
            print(json.dumps(result, ensure_ascii=False))
            return 0 if result.get("status") == "COMPLETED" else 2
        if args.command in RESEARCH_COMMANDS:
            result = runtime.dispatch(args.command, args, dispatcher=research_dispatch_module.dispatch)
            print(json.dumps(result, ensure_ascii=False))
            return 0
        if args.command == "run-once":
            result = agent.run_once(
                args.objective, dataset_id=args.dataset,
                diagnosis_id=args.diagnosis_id, remedy_id=args.remedy_id,
                allow_remedy_round_overrun=args.allow_remedy_round_overrun)
        elif args.command == "run":
            result = agent.run_case(args.objective, args.max_batches,
                                    dataset_id=args.dataset,
                                    diagnosis_id=args.diagnosis_id, remedy_id=args.remedy_id,
                                    allow_remedy_round_overrun=args.allow_remedy_round_overrun)
        else:
            result = RecoveryCoordinator(root).recover(
                args.batch_dir, gateway=gateway, agent=agent, config=cfg)
        if args.command == "run":
            print(json.dumps(result, ensure_ascii=False))
        else:
            summary = {"dataset_id": result["dataset_id"],
                       "alpha_ids": result["alpha_ids"],
                       "candidate_status": result["candidate_status"]}
            ppa = {alpha_id: verdict["ppa_eligibility"]
                   for alpha_id, verdict in result.get("gate", {}).items()
                   if "ppa_eligibility" in verdict}
            if ppa:
                summary["ppa_eligibility"] = ppa
            print(json.dumps(summary, ensure_ascii=False))
        return 0
    except Exception as exc:
        if isinstance(exc, ScopeDiscoveryError):
            write_progress(f"研究范围核验失败 · {exc}")
        else:
            write_progress(f"研究已暂停，异常类型：{type(exc).__name__}")
        print(f"research paused: {exc}", file=sys.stderr)
        return 1
    finally:
        try:
            gateway.shutdown()
        except Exception:
            pass
        lock.__exit__(None, None, None)
