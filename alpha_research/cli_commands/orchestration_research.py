"""Research readiness and research-control command adapters."""
import json

from alpha_research.orchestration.engine import OrchestrationError
from alpha_research.orchestration.research_preparation import inspect_research_preparation
from alpha_research.orchestration.research_runtime_adapter import inspect_runtime_attempt
from alpha_research.orchestration.research_control_plane import inspect_research_control_plane
from alpha_research.orchestration.research_runtime_plan import inspect_research_runtime_plan
from alpha_research.orchestration.research_grant_audit import (
    inspect_research_grant_claim, reserve_research_grant_audit,
)
from alpha_research.orchestration.research_catalog_protocol import inspect_catalog_read_contract
from alpha_research.orchestration.research_only_admission import (
    build_research_issuer_request, inspect_research_live_readiness,
)


def run_research_command(args, root, config_path, registry_path, prepared,
                         effective, policy, config_source, orchestrator):
        if args.command == "orchestration-local-pilot-readiness":
            # Reuse the exact Pilot task/identity/campaign guards, but never
            # construct Gateway/Model or reserve any simulation/model budget.
            from alpha_research.orchestration.local_regular_pilot import (
                validate_local_pilot_task,
            )
            from alpha_research.preflight import local_preflight
            blockers = []
            scope = None
            try:
                request = validate_local_pilot_task(
                    orchestrator, args.task_id, effective, policy)
                scope = {
                    key: request.get(key) for key in (
                        "region", "delay", "universe", "dataset_ids", "category")
                }
                # A ready preflight Region alone does not prove the persisted
                # Scope still matches the immutable Task. Check all pinned
                # dimensions before suggesting any future real Pilot.
                configured = prepared.get("scope") or {}
                for field in ("region", "delay", "universe", "category"):
                    fixed = configured.get(field)
                    if fixed is not None and (
                            type(fixed) is not type(request.get(field))
                            or fixed != request.get(field)):
                        blockers.append("configured " + field + " conflicts with Task")
                dataset = configured.get("dataset_id")
                if dataset is not None and request.get("dataset_ids") != [dataset]:
                    blockers.append("configured dataset_id conflicts with Task")
            except (OSError, ValueError, TypeError) as exc:
                blockers.append(str(exc))
            local = local_preflight(
                config_path, registry_path, lead=args.lead,
                executor=args.executor,
                region=scope["region"] if scope is not None else None)
            for field in (
                    "config", "scope", "models", "model_budget",
                    "brain_credentials"):
                if local[field] != "READY_LOCAL":
                    blockers.append("local " + field + ": " + local[field])
            report = {
                "schema_version": 1,
                "status": (
                    "PILOT_LOCAL_READY_NOT_AUTHORIZED" if not blockers
                    else "PILOT_LOCAL_BLOCKED"),
                "task_id": args.task_id,
                "workflow": "regular",
                "scope": scope,
                "config_source": config_source,
                "blockers": blockers,
                "local_checks": {key: local[key] for key in (
                    "config", "scope", "models", "model_budget",
                    "brain_credentials")},
                "model_invoked": False,
                "brain_invoked": False,
                "brain_read_verified": False,
                "simulation_authorized": False,
                "alpha_submission_authorized": False,
                "live_dispatch_invoked": False,
                "explicit_user_authorization_required": True,
            }
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0 if not blockers else 2
        if args.command == "orchestration-research-prepare-status":
            result = inspect_research_preparation(
                orchestrator, args.task_id)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "orchestration-research-runtime-status":
            result = inspect_runtime_attempt(
                orchestrator, args.task_id)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "orchestration-research-status":
            result = inspect_research_control_plane(
                orchestrator, args.task_id, effective, policy)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "orchestration-research-runtime-plan":
            if (args.receipt is None) != (args.trust_policy is None):
                raise OrchestrationError(
                    "research receipt and trust must be supplied together")
            if (args.global_consumption_ack is None) != (
                    args.consumer_trust_policy is None):
                raise OrchestrationError(
                    "global consumption ACK and consumer trust must be paired")
            receipt = (json.loads(args.receipt.read_text(encoding="utf-8"))
                       if args.receipt is not None else None)
            trust = (json.loads(args.trust_policy.read_text(encoding="utf-8"))
                     if args.trust_policy is not None else None)
            global_ack = (
                json.loads(args.global_consumption_ack.read_text(encoding="utf-8"))
                if args.global_consumption_ack is not None else None)
            consumer_trust = (
                json.loads(args.consumer_trust_policy.read_text(encoding="utf-8"))
                if args.consumer_trust_policy is not None else None)
            result = inspect_research_runtime_plan(
                orchestrator, args.task_id, effective, policy,
                receipt=receipt, trust_policy=trust,
                input_tokens=args.input_tokens,
                max_output_tokens=args.max_output_tokens,
                global_ack=global_ack, consumer_trust=consumer_trust)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "orchestration-research-grant-audit-status":
            result = inspect_research_grant_claim(
                orchestrator, args.task_id)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "orchestration-research-catalog-contract":
            result = inspect_catalog_read_contract(
                orchestrator, args.task_id)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "orchestration-research-grant-audit-reserve":
            receipt = json.loads(args.receipt.read_text(encoding="utf-8"))
            trust = json.loads(args.trust_policy.read_text(encoding="utf-8"))
            result = reserve_research_grant_audit(
                orchestrator, args.task_id,
                effective, policy, receipt, trust)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "orchestration-research-issuer-request":
            result = build_research_issuer_request(
                orchestrator, args.task_id, effective, policy)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        if args.command == "orchestration-research-live-readiness":
            if (args.receipt is None) != (args.trust_policy is None):
                raise OrchestrationError(
                    "research receipt and issuer trust policy must be paired")
            receipt = (json.loads(args.receipt.read_text(encoding="utf-8"))
                       if args.receipt is not None else None)
            trust = (json.loads(args.trust_policy.read_text(encoding="utf-8"))
                     if args.trust_policy is not None else None)
            result = inspect_research_live_readiness(
                orchestrator, args.task_id, effective, policy,
                config_source=config_source,
                receipt=receipt, trust_policy=trust)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
    return None
