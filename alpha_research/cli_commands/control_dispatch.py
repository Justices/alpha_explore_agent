"""Read-only, maintenance and orchestration command dispatch."""
import json
import sys

from alpha_research.config import is_default_config_path, load_config
from alpha_research.integrations.model_errors import ModelError
from alpha_research.workflows.regular.agent import ResearchAgent
from alpha_research.orchestration.runtime_config import prepare_registered_model_runtime
from alpha_research.orchestration.engine import MainOrchestrator, OrchestrationError
from alpha_research.orchestration.offline_adapter import OfflineResearchAdapter
from alpha_research.orchestration.recovery import RecoveryCoordinator, RecoveryError
from alpha_research.orchestration.execution_trace import inspect_execution_trace
from alpha_research.state.operation_lock import SubmissionGateError
from alpha_research.state.records import ResearchRecordStore
from alpha_research.state.store import update_stop_flag
from alpha_research.state.writer_lock import SingleWriterLock, WriterLockError
from alpha_research.qualification.pool import CandidatePool, policy_hash
from alpha_research.cli_commands.orchestration import (
    ORCHESTRATION_COMMANDS, run_orchestration_command,
)
from alpha_research.cli_commands.status import run_status_command
from alpha_research.cli_commands.models import run_models_command
from alpha_research.cli_commands.diagnostics import PROBE_COMMANDS, run_probe_command
from alpha_research.cli_commands.knowledge import KNOWLEDGE_COMMANDS, run_knowledge_command
from alpha_research.cli_commands.canary import CANARY_COMMANDS, run_canary_command


def dispatch_control_command(args, root, stop_flag, registry_path,
                             registry_assignments, dependencies):
    if args.command == "orchestration-execution-trace":
        try:
            report = inspect_execution_trace(root, args.task_id)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            print(f"execution trace unavailable: {exc}", file=sys.stderr)
            return 2
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["status"] == "TRACE_VERIFIED" else 2
    if args.command == "recover-task":
        try:
            task = MainOrchestrator(root).load(args.task_id)
            pilot = (task["checkpoints"].get("validate") or {}).get(
                "mode") == "supervised_local_real_pilot"
            if pilot or args.saved_review_call is not None:
                if not pilot or args.workflow != "regular" or not args.saved_review_call:
                    raise RecoveryError("Local Regular Pilot recovery requires --saved-review-call")
                from alpha_research.orchestration.saved_pilot_recovery import recover_saved_pilot
                with SingleWriterLock(root / "state" / "agent.lock"):
                    config = load_config(
                        args.config or root / "config" / "nastu_quant.json", initialize=False)
                    config = prepare_registered_model_runtime(
                        config, registry_assignments, registry_path)
                    outcome = recover_saved_pilot(root, args.task_id, args.saved_review_call, config)
                print(json.dumps(outcome, ensure_ascii=False))
                return 0 if outcome["status"] == "COMPLETED" else 2
        except (OSError, ValueError, KeyError, TypeError, ModelError, WriterLockError) as exc:
            print(f"Task recovery blocked: {exc}", file=sys.stderr)
            return 2
    if args.command == "orchestration-e2e-offline":
        # Offline-only command: never construct Gateway, Model SDK, or a
        # ResearchAgent. Its dedicated State Root is permanently mock-only.
        from alpha_research.orchestration.offline_e2e import run_offline_e2e
        try:
            report = run_offline_e2e(args, root, registry_assignments, registry_path)
        except (OSError, ValueError, TypeError, WriterLockError) as exc:
            print(f"offline E2E refused: {exc}", file=sys.stderr)
            return 2
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["status"] == "OFFLINE_E2E_PASSED" else 2
    if args.command in PROBE_COMMANDS:
        return run_probe_command(args, root, registry_path,
                                 gateway_factory=dependencies.gateway_factory)
    if args.command == "models":
        return run_models_command(
            args, root, registry_path, registry_assignments,
            model_probe=dependencies.model_probe)
    if args.command in {"stop", "resume"}:
        try:
            update_stop_flag(stop_flag, args.command == "stop")
        except (OSError, SubmissionGateError, ValueError) as exc:
            # A symlinked stop flag is unsafe and cannot be overwritten.
            print(f"stop state not changed: {exc}", file=sys.stderr)
            return 1
        print(json.dumps({"stopped": args.command == "stop"}))
        return 0
    if args.command in ORCHESTRATION_COMMANDS:
        return run_orchestration_command(
            args, root, registry_assignments, registry_path,
            verify_external_consent=dependencies.verify_external_consent,
            reserve_consent_for_audit=dependencies.reserve_consent_for_audit)
    if args.command in {"orchestrate-offline", "orchestration-status"}:
        try:
            with SingleWriterLock(root / "state" / "agent.lock"):
                if args.command == "orchestration-status":
                    result = MainOrchestrator(root).load(args.task_id)
                else:
                    fixtures = json.loads(args.fixtures.read_text(encoding="utf-8"))
                    runner = MainOrchestrator(root, adapter=OfflineResearchAdapter(fixtures))
                    if args.task_id:
                        result = runner.resume(args.task_id)
                    else:
                        if not args.workflow or not args.objective:
                            raise OrchestrationError("workflow and objective are required for a new task")
                        request = {"objective": args.objective}
                        if args.alpha_id:
                            request["alpha_id"] = args.alpha_id
                        task = runner.create(args.workflow, request, budget=args.budget)
                        result = runner.execute(task["task_id"])
        except (OSError, ValueError, TypeError, WriterLockError) as exc:
            print(f"offline orchestration failed: {exc}", file=sys.stderr)
            return 1
        print(json.dumps(result, ensure_ascii=False))
        return 0
    if args.command == "rebuild-pools":
        try:
            config_path = args.config or root / "config" / "nastu_quant.json"
            cfg = load_config(
                config_path,
                initialize=(args.config is None or is_default_config_path(config_path, root)))
            with SingleWriterLock(root / "state" / "agent.lock"):
                index = CandidatePool(ResearchRecordStore(root)).sync_index(
                    current_policy_sha256=policy_hash(cfg))
        except (OSError, ValueError, KeyError, TypeError, WriterLockError) as exc:
            print(f"pool rebuild failed: {exc}", file=sys.stderr)
            return 1
        print(json.dumps(index, ensure_ascii=False))
        return 0
    if args.command == "status":
        return run_status_command(args, root, stop_flag)
    if args.command == "void":
        try:
            with SingleWriterLock(root / "state" / "agent.lock"):
                agent = ResearchAgent(None, None, {}, root / "runs")
                record = agent.void_batch(args.batch_dir, args.reason)
            print(json.dumps(record, ensure_ascii=False))
            return 0
        except Exception as exc:
            print(f"void rejected: {exc}", file=sys.stderr)
            return 1
    if args.command in KNOWLEDGE_COMMANDS:
        return run_knowledge_command(args, root)
    if args.command in CANARY_COMMANDS:
        return run_canary_command(args, root, gateway_factory=dependencies.gateway_factory)
    return None
