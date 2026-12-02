"""Read-only orchestration commands that do not require model role selection."""
import json

from alpha_research.config import load_config
from alpha_research.state.writer_lock import SingleWriterLock
from alpha_research.orchestration.engine import MainOrchestrator
from alpha_research.orchestration.recovery import RecoveryCoordinator
from alpha_research.orchestration.release_gate import inspect_production_release_gate
from alpha_research.orchestration.simulation_recovery_audit import inspect_simulation_recovery_evidence
from alpha_research.orchestration.research_p12_admission import inspect_p12_production_admission


def run_unprivileged_command(args, root):
        # Audits and manual handoff are read-only/local operations. They must
        # not require selecting Lead/Executor roles or preparing a model runtime.
        if args.command == "orchestration-recovery-takeover":
            with SingleWriterLock(root / "state" / "agent.lock"):
                result = RecoveryCoordinator(root).record_manual_takeover(
                    args.target, operator=args.operator, decision=args.decision,
                    reason=args.reason, evidence_refs=args.evidence,
                    task_id=args.task_id)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command in {
                "orchestration-p12-admission-audit",
                "orchestration-release-gate",
                "orchestration-simulation-recovery-audit"}:
            config_path = args.config or root / "config" / "nastu_quant.json"
            cfg = load_config(config_path, initialize=False)
            config_source = "user_config" if config_path.is_file() else "missing_config"
            model_config = cfg.get("model") or {}
            policy = cfg.get("model_governance") or {}
            orchestrator = MainOrchestrator(root)
            if args.command == "orchestration-p12-admission-audit":
                result = inspect_p12_production_admission(
                    orchestrator, args.task_id, model_config, policy,
                    config_source=config_source,
                    platform_read_evidence_id=args.platform_read_evidence_id)
            elif args.command == "orchestration-release-gate":
                result = inspect_production_release_gate(
                    orchestrator, args.task_id, model_config, policy,
                    config_source=config_source,
                    platform_read_evidence_id=args.platform_read_evidence_id)
            else:
                result = inspect_simulation_recovery_evidence(
                    orchestrator, args.task_id, policy)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
    return None
