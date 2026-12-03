"""Adapters for orchestration audit, recovery and offline task commands."""

import json
import sys

from alpha_research.config import load_config
from alpha_research.integrations.model.errors import ModelError
from alpha_research.application.model_setup import prepare_registered_model_runtime
from alpha_research.errors import ResearchControlError
from alpha_research.orchestration.control.service import ControlTaskService
from alpha_research.orchestration.execution.offline import OfflineResearchAdapter
from alpha_research.orchestration.recovery.contracts import RecoveryError
from alpha_research.orchestration.evidence.trace import inspect_execution_trace
from alpha_research.state.writer_lock import SingleWriterLock, WriterLockError
from alpha_research.cli_commands.orchestration import (
    ORCHESTRATION_COMMANDS,
    run_orchestration_command,
)


def dispatch_orchestration_control(
    args, root, registry_path, registry_assignments, dependencies
):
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
            task = ControlTaskService(root).load(args.task_id)
            pilot = (task["checkpoints"].get("validate") or {}).get(
                "mode"
            ) == "supervised_local_real_pilot"
            if pilot or args.saved_review_call is not None:
                if (
                    not pilot
                    or args.workflow != "regular"
                    or not args.saved_review_call
                ):
                    raise RecoveryError(
                        "Local Regular Pilot recovery requires --saved-review-call"
                    )
                from alpha_research.application.pilot_recovery import (
                    recover_saved_pilot,
                )

                with SingleWriterLock(root / "state" / "agent.lock"):
                    config = load_config(
                        args.config or root / "config" / "nastu_quant.json",
                        initialize=False,
                    )
                    config = prepare_registered_model_runtime(
                        config, registry_assignments, registry_path
                    )
                    outcome = recover_saved_pilot(
                        root, args.task_id, args.saved_review_call, config
                    )
                print(json.dumps(outcome, ensure_ascii=False))
                return 0 if outcome["status"] == "COMPLETED" else 2
        except (
            OSError,
            ValueError,
            KeyError,
            TypeError,
            ModelError,
            WriterLockError,
        ) as exc:
            print(f"Task recovery blocked: {exc}", file=sys.stderr)
            return 2
    if args.command == "orchestration-e2e-offline":
        # Offline-only command: never construct Gateway, Model SDK, or a
        # ResearchAgent. Its dedicated State Root is permanently mock-only.
        from alpha_research.orchestration.execution.rehearsal import run_offline_e2e

        try:
            report = run_offline_e2e(args, root, registry_assignments, registry_path)
        except (OSError, ValueError, TypeError, WriterLockError) as exc:
            print(f"offline E2E refused: {exc}", file=sys.stderr)
            return 2
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["status"] == "OFFLINE_E2E_PASSED" else 2
    if args.command in ORCHESTRATION_COMMANDS:
        return run_orchestration_command(
            args,
            root,
            registry_assignments,
            registry_path,
            verify_external_consent=dependencies.verify_external_consent,
            reserve_consent_for_audit=dependencies.reserve_consent_for_audit,
        )
    if args.command in {"orchestrate-offline", "orchestration-status"}:
        try:
            with SingleWriterLock(root / "state" / "agent.lock"):
                if args.command == "orchestration-status":
                    result = ControlTaskService(root).load(args.task_id)
                else:
                    fixtures = json.loads(args.fixtures.read_text(encoding="utf-8"))
                    runner = ControlTaskService(
                        root, adapter=OfflineResearchAdapter(fixtures)
                    )
                    if args.task_id:
                        result = runner.resume(args.task_id)
                    else:
                        if not args.workflow or not args.objective:
                            raise ResearchControlError(
                                "workflow and objective are required for a new task"
                            )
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
    return None
