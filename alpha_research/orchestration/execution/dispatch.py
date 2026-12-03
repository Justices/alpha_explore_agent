"""CLI-facing routing for V1.1 workflows.

The CLI owns authentication and locking. Each workflow package owns research
behavior and persisted results.
"""

from alpha_research.simulation.ports import CaseBinding, PlatformCasePort
from alpha_research.application.workflow_composition import build_workflow_recovery
from alpha_research.workflows.regular.campaign.repository import CampaignRepository
from alpha_research.state.records import ResearchRecordStore

from pathlib import Path
from uuid import uuid4

from alpha_research.state.store import atomic_write_json
from alpha_research.workflows.regular.scope import discover_regular_scope

from alpha_research.application.regular_composition import build_regular_workflow
from alpha_research.application.workflow_composition import build_super_scope, build_super_workflow
from alpha_research.application.workflow_composition import build_source_snapshots, build_optimization_workflow
from alpha_research.orchestration.recovery import RecoveryCoordinator
from alpha_research.state.mock_workspace import marker_path
from alpha_research.state.mock_workspace import inspect_mock_workspace
from alpha_research.workflows.iteration import run_bounded_iterations


COMMANDS = {"plan-regular", "run-campaign", "plan-super", "run-super", "plan-optimization", "run-optimization", "recover-research"}


def _constraint(supplied, configured, name):
    if supplied is not None and configured is not None and supplied != configured:
        raise ValueError(f"requested {name} conflicts with configured scope")
    return configured if supplied is None else supplied


def _regular_scope(args, cfg):
    configured = cfg.get("scope") or {}
    region = _constraint(args.region, configured.get("region"), "Region")
    fixed_dataset = configured.get("dataset_id")
    if fixed_dataset and args.dataset and args.dataset != [fixed_dataset]:
        raise ValueError("requested Datasets conflict with configured scope")
    return {
        "region": region,
        "dataset_ids": args.dataset or ([fixed_dataset] if fixed_dataset else None),
        "category": _constraint(args.category, configured.get("category"), "Category"),
        "delay": _constraint(args.delay, configured.get("delay"), "Delay"),
        "universe": _constraint(args.universe, configured.get("universe"), "Universe"),
    }


def dispatch(command, args, cfg, root: Path, gateway, agent=None, execution_context=None, *,
             model=None, stop_signals=None):
    if command not in COMMANDS:
        raise ValueError(f"unknown research workflow command: {command}")
    # Defense in depth: the domain dispatcher must not trust callers who
    # bypass CLI command guards. A marked workspace can use only explicitly
    # synthetic Gateway / Agent objects.
    marker = marker_path(root)
    if marker.exists() or marker.is_symlink():
        inspect_mock_workspace(root)
        if not getattr(gateway, "is_offline_mock", False):
            raise ValueError("live Gateway forbidden in offline mock workspace")
        if agent is not None and not getattr(
                getattr(agent, "model", None), "is_offline_mock", False):
            raise ValueError("live model forbidden in offline mock workspace")
        if model is not None and not getattr(model, "is_offline_mock", False):
            raise ValueError("live model forbidden in offline mock workspace")
    if command == "recover-research":
        return RecoveryCoordinator(root, simulation_recover=build_workflow_recovery(gateway, root, cfg).recover).recover(args.intent_path, gateway=gateway, config=cfg)
    if command in {"plan-optimization", "run-optimization"}:
        region = _constraint(args.region, (cfg.get("scope") or {}).get("region"),
                             "Region")
        if command == "run-optimization":
            if model is None:
                raise ValueError("Optimization model is unavailable")
            max_iterations = getattr(args, "max_iterations", 1)
            return run_bounded_iterations(
                root, workflow="optimization", objective=args.objective,
                scope={"source_alpha_id": args.alpha_id, "region": region},
                source_ref=args.alpha_id, max_iterations=max_iterations,
                stop_flag=stop_signals,
                execution_context=execution_context,
                run_one=lambda _number, research_id: build_optimization_workflow(gateway, model, cfg, root, stop_flag=stop_signals).execute(alpha_id=args.alpha_id,
                                                         objective=args.objective,
                                                         region=region,
                                                         execution_context=execution_context,
                                                         research_id=research_id))
        source_run_id = uuid4().hex
        return build_source_snapshots(gateway, root).capture(
                   binding=CaseBinding(source_run_id, source_run_id), alpha_id=args.alpha_id,
                   objective=args.objective,
                   region=region)
    if command in {"plan-super", "run-super"}:
        configured = cfg.get("scope") or {}
        region = _constraint(args.region, configured.get("region"), "Region")
        delay = _constraint(args.delay, configured.get("delay"), "Delay")
        if command == "run-super":
            if model is None:
                raise ValueError("Super research model is unavailable")
            max_iterations = getattr(args, "max_iterations", 1)
            return run_bounded_iterations(
                root, workflow="super", objective=args.objective,
                scope={"region": region, "delay": delay},
                source_ref=None, max_iterations=max_iterations,
                stop_flag=stop_signals,
                execution_context=execution_context,
                run_one=lambda _number, research_id: build_super_workflow(gateway, model, cfg, root, stop_flag=stop_signals).execute(region=region,
                                                         objective=args.objective,
                                                         delay=delay,
                                                         execution_context=execution_context,
                                                         research_id=research_id))
        return build_super_scope(gateway, root).prepare(region=region,
                   objective=args.objective,
                   delay=delay)
    if command == "run-campaign":
        if agent is None:
            raise ValueError("Regular Campaign executor is unavailable")
        if execution_context is None and getattr(args, "simulation_slots", None) is not None:
            if agent.simulation_slots != args.simulation_slots:
                raise ValueError("simulation allocation differs from the assembled workflow")
        resume_id = getattr(args, "resume_campaign", None)
        if resume_id:
            _, saved = CampaignRepository(root, ResearchRecordStore(root)).load(resume_id)
            return build_regular_workflow(agent, gateway).execute(resume_campaign_id=resume_id,
                                        execution_context=execution_context, **saved["request"])
        return build_regular_workflow(agent, gateway).execute(objective=args.objective, max_batches=args.max_batches,
            ppa_profile=args.ppa, execution_context=execution_context, **_regular_scope(args, cfg))
    scope = _regular_scope(args, cfg)
    plan_id = uuid4().hex
    gateway = PlatformCasePort(gateway, CaseBinding(case_key=plan_id, run_id=uuid4().hex))
    result = discover_regular_scope(gateway, **scope)
    result["plan_id"] = plan_id
    result["status"] = "planned" if result["coverage_complete"] else "unresolved"
    atomic_write_json(Path(root) / "state" / "research_v1_1" / "plans" /
                      f"{plan_id}.json", result)
    return result
