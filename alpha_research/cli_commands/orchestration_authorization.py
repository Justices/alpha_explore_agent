"""Simulation-scope, consent, admission and dispatch audit commands."""
import json
import sys

from alpha_research.orchestration.engine import OrchestrationError
from alpha_research.orchestration.simulation_dispatch_preflight import inspect_simulation_dispatch_gate
from alpha_research.orchestration.pre_dispatch_escrow import (
    inspect_pre_dispatch_escrow, reserve_pre_dispatch_escrow,
)
from alpha_research.orchestration.manifest_builder import inspect_generated_manifest
from alpha_research.orchestration.authorization_handoff import (
    build_scope_issuer_request, build_operator_consent_issuer_request,
)
from alpha_research.orchestration.operator_consent import inspect_consent_reservation
from alpha_research.orchestration.simulation_attempt_admission import (
    stage_simulation_attempt, inspect_staged_simulation_attempt,
)
from alpha_research.orchestration.simulation_scope import inspect_simulation_scope
from alpha_research.orchestration.execution_reservation import reserve_non_executable_receipt
from alpha_research.orchestration.execution_authorization import inspect_execution_receipt
from alpha_research.orchestration.admission_audit import audit_execution_admission


def run_authorization_command(args, root, effective, policy, config_source,
                              orchestrator, verify_external_consent,
                              reserve_consent_for_audit, resolve_simulation_manifest):
        if args.command == "orchestration-simulation-dispatch-audit":
            result = inspect_simulation_dispatch_gate(
                orchestrator, args.task_id, policy)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "orchestration-predispatch-escrow-reserve":
            result = reserve_pre_dispatch_escrow(
                orchestrator, args.task_id, policy)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "orchestration-manifest-status":
            result = inspect_generated_manifest(
                orchestrator, args.task_id)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "orchestration-scope-issuer-request":
            if args.manifest is not None and not args.manifest.is_file():
                print(
                    "orchestration preparation failed: --manifest file not found; "
                    "provide the real path to a separately reviewed "
                    "Simulation manifest JSON (example paths are not files)",
                    file=sys.stderr)
                return 2
            manifest = resolve_simulation_manifest(
                orchestrator, args.task_id, args.manifest)
            if manifest is None:
                result = inspect_generated_manifest(
                    orchestrator, args.task_id)
                print(json.dumps(result, ensure_ascii=False, indent=2))
                return 0
            result = build_scope_issuer_request(
                orchestrator, args.task_id,
                effective, policy, manifest)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "orchestration-consent-issuer-request":
            result = build_operator_consent_issuer_request(
                orchestrator, args.task_id, effective, policy)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command in {"orchestration-consent-verify",
                            "orchestration-consent-reserve"}:
            receipt = json.loads(args.receipt.read_text(encoding="utf-8"))
            trust_policy = json.loads(
                args.trust_policy.read_text(encoding="utf-8"))
            if args.command == "orchestration-consent-verify":
                result = verify_external_consent(
                    orchestrator, args.task_id,
                    effective, policy, receipt, trust_policy)
            else:
                result = reserve_consent_for_audit(
                    orchestrator, args.task_id,
                    effective, policy, receipt, trust_policy)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "orchestration-predispatch-escrow-status":
            result = inspect_pre_dispatch_escrow(
                orchestrator, args.task_id, policy)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "orchestration-consent-status":
            result = inspect_consent_reservation(
                orchestrator, args.task_id)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "orchestration-simulation-stage-status":
            result = inspect_staged_simulation_attempt(
                orchestrator, args.task_id)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "orchestration-simulation-stage":
            receipt = json.loads(args.receipt.read_text(encoding="utf-8"))
            manifest = resolve_simulation_manifest(
                orchestrator, args.task_id, args.manifest)
            if manifest is None:
                raise OrchestrationError(
                    "Agent Simulation manifest not ready; no research candidate recorded")
            result = stage_simulation_attempt(
                orchestrator, args.task_id, effective, policy,
                receipt, manifest)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "orchestration-simulation-scope-check":
            # Read-only verifier: no lock, Gateway, model or intent write.
            receipt = json.loads(args.receipt.read_text(encoding="utf-8"))
            manifest = resolve_simulation_manifest(
                orchestrator, args.task_id, args.manifest)
            if manifest is None:
                raise OrchestrationError(
                    "Agent Simulation manifest not ready; no research candidate recorded")
            result = inspect_simulation_scope(
                orchestrator, args.task_id, effective, policy,
                receipt, manifest)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "orchestration-authorization-reserve":
            # The only write is a single-use non-executable audit journal.
            # There is no provider, Gateway, Simulation or dispatch here.
            receipt = json.loads(args.receipt.read_text(encoding="utf-8"))
            result = reserve_non_executable_receipt(
                orchestrator, args.task_id, effective, policy,
                receipt)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "orchestration-authorization-inspect":
            # Verify-only receipt path. No writer lock, no admission journal
            # reservation, no provider or gateway constructed.
            receipt = json.loads(args.receipt.read_text(encoding="utf-8"))
            result = inspect_execution_receipt(
                orchestrator, args.task_id, effective, policy,
                receipt)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "orchestration-admission-audit":
            # A read-only audit must not create a writer/execution lock file.
            result = audit_execution_admission(
                orchestrator, args.task_id, effective, policy,
                config_source=config_source)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
    return None
