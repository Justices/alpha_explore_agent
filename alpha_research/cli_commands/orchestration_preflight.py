"""Read-only orchestration commands that do not require model role selection."""

import json

from alpha_research.config import load_config
from alpha_research.state.task_workspace import task_identity
from alpha_research.orchestration.tasks.repository import TaskRepository
from alpha_research.orchestration.recovery.control_target import ControlRecoveryTarget
from alpha_research.orchestration.recovery.contracts import RecoveryError
from alpha_research.state.writer_lock import SingleWriterLock
from alpha_research.orchestration.control.service import ControlTaskService
from alpha_research.orchestration.recovery.disposition import ManualRecoveryDisposition
from alpha_research.orchestration.release.gate import inspect_production_release_gate
from alpha_research.orchestration.recovery.simulation import (
    inspect_simulation_recovery_evidence,
)
from alpha_research.orchestration.admission.production import (
    inspect_production_admission,
)


def run_unprivileged_command(args, root):
    # Audits and manual handoff are read-only/local operations. They must
    # not require selecting Lead/Executor roles or preparing a model runtime.
    if args.command == "orchestration-recovery-takeover":
        workspace = root
        control = ControlTaskService(root) if args.task_id else None
        if control is not None:
            workspace = control.bindings.workspace_for(args.task_id)
        identity = task_identity(workspace)
        lease = (TaskRepository(identity[0]).execution_lock(identity[1]) if identity
                 else workspace / "state" / "agent.lock")
        with SingleWriterLock(lease):
            disposition = ManualRecoveryDisposition(workspace)
            if control is not None:
                task = control.load(args.task_id)
                pilot = (task["checkpoints"].get("validate") or {}).get("mode") == "supervised_local_real_pilot"
                binding = ControlRecoveryTarget.load(control, args.task_id, workspace, saved_pilot=pilot)
                if disposition.inspector.resolve_target(args.target) != binding.reference:
                    raise RecoveryError("manual takeover target differs from the control task binding")
            result = disposition.record_manual_takeover(
                args.target,
                operator=args.operator,
                decision=args.decision,
                reason=args.reason,
                evidence_refs=args.evidence,
                task_id=args.task_id,
            )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    if args.command in {
        "orchestration-production-admission-audit",
        "orchestration-release-gate",
        "orchestration-simulation-recovery-audit",
    }:
        config_path = args.config or root / "config" / "nastu_quant.json"
        cfg = load_config(config_path, initialize=False)
        config_source = "user_config" if config_path.is_file() else "missing_config"
        model_config = cfg.get("model") or {}
        policy = cfg.get("model_governance") or {}
        orchestrator = ControlTaskService(root)
        if args.command == "orchestration-production-admission-audit":
            result = inspect_production_admission(
                orchestrator,
                args.task_id,
                model_config,
                policy,
                config_source=config_source,
                platform_read_evidence_id=args.platform_read_evidence_id,
            )
        elif args.command == "orchestration-release-gate":
            result = inspect_production_release_gate(
                orchestrator,
                args.task_id,
                model_config,
                policy,
                config_source=config_source,
                platform_read_evidence_id=args.platform_read_evidence_id,
            )
        else:
            result = inspect_simulation_recovery_evidence(
                orchestrator, args.task_id, policy
            )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    return None
