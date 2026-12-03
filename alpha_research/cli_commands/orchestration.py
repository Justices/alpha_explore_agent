"""Orchestration CLI router and shared runtime preparation."""
import json
import sys

from alpha_research.state.writer_lock import WriterLockError
from alpha_research.errors import ResearchControlError
from alpha_research.orchestration.control.service import ControlTaskService
from alpha_research.orchestration.evidence.manifest import read_generated_manifest
from alpha_research.application.model_setup import prepare_registered_model_runtime
from alpha_research.application.model_setup import load_preparation_config
from alpha_research.config import is_default_config_path
from alpha_research.cli_commands.orchestration_preflight import run_unprivileged_command
from alpha_research.cli_commands.orchestration_research import run_research_command
from alpha_research.cli_commands.orchestration_authorization import (run_authorization_command,
)
from alpha_research.cli_commands.orchestration_execution import run_execution_command


ORCHESTRATION_COMMANDS = frozenset({"orchestration-local-pilot-readiness",
                        "orchestration-prepare", "orchestration-handoff",
                        "orchestration-recovery-check", "orchestration-run",
                        "orchestration-domain-mock",
                        "orchestration-research-prepare",
                        "orchestration-research-prepare-status",
                        "orchestration-research-runtime-status",
                        "orchestration-research-runtime-plan",
                        "orchestration-research-status",
                        "orchestration-research-issuer-request",
                        "orchestration-research-live-readiness",
                        "orchestration-research-grant-audit-reserve",
                        "orchestration-research-grant-audit-status",
                        "orchestration-research-catalog-contract",
                        "orchestration-admission-audit",
                        "orchestration-authorization-inspect",
                        "orchestration-authorization-reserve",
                        "orchestration-simulation-scope-check",
                        "orchestration-simulation-stage",
                        "orchestration-simulation-stage-status",
                        "orchestration-consent-status",
                        "orchestration-consent-verify",
                        "orchestration-consent-reserve",
                        "orchestration-scope-issuer-request",
                        "orchestration-manifest-status",
                        "orchestration-consent-issuer-request",
                        "orchestration-predispatch-escrow-reserve",
                        "orchestration-predispatch-escrow-status",
                        "orchestration-simulation-recovery-audit",
                        "orchestration-recovery-takeover",
                        "orchestration-release-gate",
                        "orchestration-production-admission-audit",
                        "orchestration-simulation-dispatch-audit",})


def _resolve_simulation_manifest(orchestrator, task_id, manifest_path):
    """Auto-load the Agent snapshot; legacy overrides may not drift from it."""
    generated = read_generated_manifest(orchestrator, task_id)
    if manifest_path is None:
        return generated
    candidate = json.loads(manifest_path.read_text(encoding="utf-8"))
    if generated is not None and candidate != generated:
        raise ResearchControlError(
            "external manifest conflicts with Agent-pinned Simulation snapshot")
    return candidate


def run_orchestration_command(args, root, registry_assignments, registry_path, *,
                              verify_external_consent, reserve_consent_for_audit,):
    try:
        result = run_unprivileged_command(args, root)
        if result is not None:
            return result
        if set(registry_assignments) != {"research_lead", "research_executor"}:
            raise ResearchControlError(
                "both --lead and --executor registrations are required")
        config_path = args.config or root / "config" / "nastu_quant.json"
        cfg, config_source = load_preparation_config(
            config_path,
            explicit=(args.config is not None
                      and not is_default_config_path(config_path, root)),)
        prepared = prepare_registered_model_runtime(
            cfg, registry_assignments, registry_path)
        policy = prepared["model_governance"]
        effective = prepared["model"]
        orchestrator = ControlTaskService(root)

        result = run_research_command(
            args, root, config_path, registry_path, prepared, effective,
            policy, config_source, orchestrator,)
        if result is not None:
            return result
        result = run_authorization_command(
            args, root, effective, policy, config_source, orchestrator,
            verify_external_consent, reserve_consent_for_audit,
            _resolve_simulation_manifest,)
        if result is not None:
            return result
        return run_execution_command(
            args, root, registry_path, cfg, config_source, effective,
            policy, orchestrator,)
    except (OSError, ValueError, TypeError, KeyError, RuntimeError,
            WriterLockError,) as exc:
        # Show safe configuration-path diagnostics without echoing credentials,
        # model backend payloads or provider errors.
        if isinstance(exc, FileNotFoundError):
            print(f"orchestration preparation failed: {exc}", file=sys.stderr)
        elif isinstance(exc, ValueError) and str(exc).startswith(
                ("research configuration is ", "research configuration must ",
                 "research configuration file ", "research configuration is missing",
                 "requested Region conflicts with configured scope",
                 "requested Delay conflicts with configured scope",
                 "requested Universe conflicts with configured scope",
                 "Super/Optimization Simulation requires explicit Universe",
                 "Dataset, Category and PPA apply only to Regular",
                 "Agent Simulation manifest not ready;",
                 "external manifest conflicts with Agent-pinned",
                 "research receipt and issuer trust policy must be paired",
                 "research receipt and trust must be supplied together",
                 "model request limits require a signed research receipt",
                 "global consumption ACK and consumer trust must be paired",
                 "global consumption ACK requires signed research grant",)):
            print(f"orchestration preparation failed: {exc}", file=sys.stderr)
        else:
            print(f"orchestration preparation failed: {type(exc).__name__}",
                  file=sys.stderr,)
        return 2
