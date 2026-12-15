"""Evidence-only planning without model initialization or Agent execution."""

from pathlib import Path
from uuid import uuid4
from alpha_research.application.research_requests import regular_scope, scope_constraint
from alpha_research.application.workflow_composition import (
    build_super_scope,
    build_source_snapshots,
)
from alpha_research.simulation.ports import CaseBinding, PlatformCasePort
from alpha_research.state.mock_workspace import marker_path, inspect_mock_workspace
from alpha_research.state.store import atomic_write_json
from alpha_research.workflows.regular.scope import discover_regular_scope


class ResearchPlanner:
    def __init__(self, root, config, gateway):
        self.root = Path(root).resolve()
        self.config = config
        self.gateway = gateway

    def plan(self, command, args):
        if command not in {"plan-regular", "plan-super", "plan-optimization"}:
            raise ValueError("unsupported research planning command")
        marker = marker_path(self.root)
        if marker.exists() or marker.is_symlink():
            inspect_mock_workspace(self.root)
            if not getattr(self.gateway, "is_offline_mock", False):
                raise ValueError("live Gateway forbidden in offline mock workspace")
        scope = self.config.get("scope") or {}
        if command == "plan-optimization":
            run_id = uuid4().hex
            return build_source_snapshots(self.gateway, self.root).capture(
                binding=CaseBinding(run_id, run_id),
                alpha_id=args.alpha_id,
                objective=args.objective,
                region=scope_constraint(args.region, scope.get("region"), "Region"),
            )
        if command == "plan-super":
            return build_super_scope(self.gateway, self.root).prepare(
                region=scope_constraint(args.region, scope.get("region"), "Region"),
                objective=args.objective,
                delay=scope_constraint(args.delay, scope.get("delay"), "Delay"),
            )
        plan_id = uuid4().hex
        gateway = PlatformCasePort(
            self.gateway, CaseBinding(case_key=plan_id, run_id=uuid4().hex)
        )
        result = discover_regular_scope(gateway, **regular_scope(args, self.config))
        result.update(
            plan_id=plan_id,
            status="planned" if result["coverage_complete"] else "unresolved",
        )
        atomic_write_json(
            self.root / "state/research_v1_1/plans" / (plan_id + ".json"), result
        )
        return result
