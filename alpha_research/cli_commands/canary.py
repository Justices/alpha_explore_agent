"""CLI adapter for the Regular Alpha Canary workflow."""
import json
import os
import sys
from pathlib import Path

from alpha_research.state.mock_workspace import marker_path
from alpha_research.state.store import StopSignals
from alpha_research.state.writer_lock import SingleWriterLock
from alpha_research.workflows.regular.canary.service import (
    CanaryError, _canary_path, _read, _verify_plan, _prepare, _execute,
)

CANARY_COMMANDS = frozenset({
    "canary-prepare", "canary-execute", "canary-status", "canary-review",
    "canary-diagnose", "canary-design", "canary-shortlist",
    "canary-field-review", "canary-field-decision",
    "canary-distribution-audit", "canary-distribution-package",
    "canary-recordsets-observe", "canary-recordsets-review",
})

def run_canary_command(args, root: Path, *, gateway_factory):
    try:
        path = _canary_path(root, args.plan_id)
        if args.command == "canary-recordsets-review":
            from alpha_research.workflows.regular.canary.recordsets_review import review_canary_recordsets
            with SingleWriterLock(root / "state" / "agent.lock"):
                result = review_canary_recordsets(
                    root, args.plan_id, evidence_path=args.evidence_path)
            print(json.dumps(result, ensure_ascii=True, indent=2))
            return 0
        if args.command == "canary-recordsets-observe":
            if args.allow_brain_read is not True:
                raise CanaryError("explicit --allow-brain-read is required")
            if marker_path(root).exists() or marker_path(root).is_symlink():
                raise CanaryError("real BRAIN reads forbidden in mock workspace")
            if not os.environ.get("BRAIN_CREDENTIALS_FILE"):
                raise CanaryError("BRAIN_CREDENTIALS_FILE is required for read-only observation")
            from alpha_research.integrations.brain.client import BrainHttpClient
            from alpha_research.workflows.regular.canary.recordsets import observe_canary_recordsets
            client = BrainHttpClient()
            try:
                with SingleWriterLock(root / "state" / "agent.lock"):
                    result = observe_canary_recordsets(root, args.plan_id, client=client)
            finally:
                client.close()
            print(json.dumps(result, ensure_ascii=True, indent=2))
            return 0
        if args.command == "canary-distribution-package":
            from alpha_research.workflows.regular.canary.distribution_package import package_distribution
            with SingleWriterLock(root / "state" / "agent.lock"):
                result = package_distribution(
                    root, args.plan_id, evidence_dir=args.evidence_dir,
                    universe_source=args.universe_source,
                    signal_source=args.signal_source,
                    weights_source=args.weights_source,
                    universe_complete=args.universe_complete,
                    signal_exhaustive=args.signal_exhaustive,
                    weights_exhaustive=args.weights_exhaustive)
            print(json.dumps(result, ensure_ascii=True, indent=2))
            return 0
        if args.command == "canary-distribution-audit":
            from alpha_research.workflows.regular.canary.distribution import audit_distribution
            with SingleWriterLock(root / "state" / "agent.lock"):
                result = audit_distribution(
                    root, args.plan_id, evidence_dir=args.evidence_dir)
            print(json.dumps(result, ensure_ascii=True, indent=2))
            return 0
        if args.command == "canary-field-decision":
            from alpha_research.workflows.regular.canary.field_decision import decide_fields_canary
            with SingleWriterLock(root / "state" / "agent.lock"):
                result = decide_fields_canary(root, args.plan_id)
            print(json.dumps(result, ensure_ascii=True, indent=2))
            return 0
        if args.command == "canary-field-review":
            from alpha_research.workflows.regular.canary.field_review import review_fields_canary
            with SingleWriterLock(root / "state" / "agent.lock"):
                result = review_fields_canary(root, args.plan_id)
            print(json.dumps(result, ensure_ascii=True, indent=2))
            return 0
        if args.command == "canary-shortlist":
            from alpha_research.workflows.regular.canary.shortlist import shortlist_canary
            with SingleWriterLock(root / "state" / "agent.lock"):
                result = shortlist_canary(root, args.plan_id)
            print(json.dumps(result, ensure_ascii=True, indent=2))
            return 0
        if args.command == "canary-design":
            from alpha_research.workflows.regular.canary.design import design_canary
            with SingleWriterLock(root / "state" / "agent.lock"):
                result = design_canary(root, args.plan_id)
            print(json.dumps(result, ensure_ascii=True, indent=2))
            return 0
        if args.command == "canary-diagnose":
            from alpha_research.workflows.regular.canary.canary_diagnosis import diagnose_canary
            with SingleWriterLock(root / "state" / "agent.lock"):
                result = diagnose_canary(root, args.plan_id)
            print(json.dumps(result, ensure_ascii=True, indent=2))
            return 0
        if args.command == "canary-review":
            from alpha_research.workflows.regular.canary.review import review_canary
            with SingleWriterLock(root / "state" / "agent.lock"):
                result = review_canary(root, args.plan_id)
            print(json.dumps(result, ensure_ascii=True, indent=2))
            return 0
        if args.command == "canary-status":
            record = _read(path)
            print(json.dumps({
                "status": record.get("status"), "plan_id": args.plan_id,
                "batch_id": record.get("batch_id"), "alpha_id": record.get("alpha_id"),
                "may_have_posted": record.get("status") != "PREPARED",
            }, ensure_ascii=True))
            return 0
        if marker_path(root).exists() or marker_path(root).is_symlink():
            raise CanaryError("mock workspace forbids live canary")
        if StopSignals(root / "state").exists():
            raise CanaryError("research stop flag is active")
        if not os.environ.get("BRAIN_CREDENTIALS_FILE"):
            raise CanaryError("BRAIN_CREDENTIALS_FILE is required")
        if args.command == "canary-execute" and args.allow_one_simulation is not True:
            raise CanaryError("explicit --allow-one-simulation is required")
        with SingleWriterLock(root / "state" / "agent.lock"):
            if args.command == "canary-execute":
                rec = _read(path)
                if rec.get("status") != "PREPARED":
                    raise CanaryError("attempt already reserved; DO NOT RETRY")
                _verify_plan(root, args.plan_id, rec.get("plan_sha256"))
            else:
                _verify_plan(root, args.plan_id)
            gateway = gateway_factory()
            try:
                gateway.start()
                result = (_prepare(root, args.plan_id, gateway)
                          if args.command == "canary-prepare"
                          else _execute(root, args.plan_id, gateway))
                print(json.dumps(result, ensure_ascii=True, indent=2))
                return 0
            finally:
                gateway.shutdown()
    except CanaryError as exc:
        print("canary blocked: " + str(exc), file=sys.stderr)
        return 2
    except Exception as exc:
        # No provider error body, credential path or account data leaves here.
        print("canary blocked: " + type(exc).__name__, file=sys.stderr)
        return 2
