"""Resolve the selected model/agent registrations for one CLI invocation."""
from alpha_research.agents.registry import bundled_registry_path


def resolve_registry(args, root):
    registry_path = args.registry or (
        root / "config" / "model_registry.json" if
        (root / "config" / "model_registry.json").exists() else
        bundled_registry_path()
    )
    registry_assignments = {
        role: value for role, value in (
            ("research_lead", args.lead),
            ("research_executor", args.executor),
        ) if value is not None
    }
    return registry_path, registry_assignments
