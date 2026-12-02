"""Model/BRAIN runtime assembly and execution of research workflow commands."""
import json
import os
import sys
from types import SimpleNamespace

from alpha_research.agents.registry import ModelRegistryError, load_role_profile
from alpha_research.integrations.model_errors import ModelError
from alpha_research.state.store import StopSignals
from alpha_research.state.writer_lock import SingleWriterLock, WriterLockError
from alpha_research.workflows.regular.agent import ResearchAgent
from alpha_research.workflows.regular.scope import ScopeDiscoveryError
from alpha_research.orchestration.engine import MainOrchestrator
from alpha_research.orchestration.recovery import RecoveryCoordinator
from alpha_research.orchestration.runtime_config import prepare_registered_model_runtime
from alpha_research.orchestration.runtime_context import CliRuntimeContext
from alpha_research.config import is_default_config_path, load_config
from alpha_research.state.paths import expand_path
from alpha_research.orchestration.dispatch import COMMANDS as RESEARCH_COMMANDS
from alpha_research.progress import write_progress
from alpha_research.state.task_workspace import task_stop_flag
from alpha_research.orchestration import dispatch as research_dispatch_module


def run_research_runtime(args, root, identity, registry_path,
                         registry_assignments, dependencies):
    stop_signals = StopSignals(root / "state")
    if identity:
        shared, task_id = identity
        stop_signals.global_flag = shared / "state" / "stop.flag"
        stop_signals.launch_flag = task_stop_flag(shared, task_id)
    if stop_signals.exists() and args.command not in {
            "recover", "recover-research", "recover-workflow", "recover-task",
            "sync-backtest-cache", "tag-alpha"}:
        write_progress("研究已暂停，请先解除停止标记")
        print("research is stopped; no new platform work will start", file=sys.stderr)
        return 2
    config_path = args.config or root / "config" / "nastu_quant.json"
    try:
        cfg = load_config(
            config_path,
            initialize=(args.config is None or is_default_config_path(config_path, root)))
        # Planning, platform evidence and non-Regular recovery never invoke
        # an Agent or model. Do not require paid-model credentials, local
        # CLIs, role selections or registry availability for these commands.
        model_free = (
            args.command in {"plan-regular", "plan-optimization", "plan-super",
                             "recover-research", "sync-backtest-cache", "tag-alpha"}
            or (args.command in {"recover-workflow", "recover-task"}
                and args.workflow != "regular")
        )
        if model_free:
            model = None
        else:
            if registry_assignments:
                cfg = prepare_registered_model_runtime(
                    cfg, registry_assignments, registry_path)
            else:
                cfg["model"] = load_role_profile(cfg)
                if cfg["model"].get("provider") == "role_router":
                    raise ModelRegistryError(
                        "select registered roles with --lead <id> --executor <id>")
            model = dependencies.model_client_factory(cfg["model"])
    except (OSError, ValueError, KeyError, TypeError, ModelError) as exc:
        write_progress("无法加载研究配置或模型配置")
        print(f"configuration unavailable: {exc}", file=sys.stderr)
        return 2
    os.environ["NASTU_QUANT_STATE_DIR"] = str(root / "state")
    credential_env = (cfg.get("auth") or {}).get("credential_env", "BRAIN_CREDENTIALS_FILE")
    if not os.environ.get("BRAIN_CREDENTIALS_FILE") and credential_env:
        configured_credentials = os.environ.get(credential_env)
        if configured_credentials:
            os.environ["BRAIN_CREDENTIALS_FILE"] = str(
                expand_path(configured_credentials).resolve())
    if getattr(args, "brain_credentials_stdin", False):
        try:
            credentials = json.loads(sys.stdin.readline(16385))
            if not isinstance(credentials, dict):
                raise ValueError("BRAIN credentials input is invalid")
        except (OSError, ValueError):
            write_progress("无法读取工作台提供的 BRAIN 凭证")
            print("BRAIN credentials input is unavailable or invalid", file=sys.stderr)
            return 2
        gateway = dependencies.gateway_factory(credentials=credentials)
    else:
        gateway = dependencies.gateway_factory()
    agent = None
    if args.command in {"run-super", "run-optimization"}:
        agent = SimpleNamespace(model=model, stop_flag=stop_signals)
    elif args.command not in {"plan-regular", "plan-optimization", "plan-super", "recover-research",
                              "sync-backtest-cache", "tag-alpha"} and not (
            args.command in {"recover-workflow", "recover-task"} and args.workflow != "regular"):
        agent = ResearchAgent(gateway, model, cfg, root / "runs", stop_flag=stop_signals)
    lock = SingleWriterLock(root / "state" / "agent.lock")
    try:
        lock.__enter__()
    except WriterLockError as exc:
        write_progress("无法获取执行锁，请检查是否已有研究进程")
        print(f"research paused: {exc}", file=sys.stderr)
        return 2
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
            from alpha_research.orchestration.local_regular_pilot import run_local_regular_pilot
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
