"""Immutable source Alpha inspection and snapshot capture."""

from alpha_research.domain.optimization import source_properties, source_properties_digest
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.workflows.optimization.contracts import OptimizationError


def validate_source_details(details, alpha_id, region):
    """Resolve the original family and region before authorizing a new run."""
    if not isinstance(details, dict) or details.get("id") != alpha_id:
        raise OptimizationError("source Alpha details are unavailable")
    family = str(details.get("type") or "").upper()
    if family not in ("REGULAR", "SUPER"):
        raise OptimizationError("source Alpha family is unresolved")
    settings = details.get("settings")
    if not isinstance(settings, dict):
        raise OptimizationError("source Alpha settings are unavailable")
    source_region = settings.get("region")
    if not isinstance(source_region, str) or not source_region:
        raise OptimizationError("source Alpha Region is unresolved")
    if region is not None and region != source_region:
        raise OptimizationError("requested Region conflicts with source Alpha")
    definition = source_properties(details)
    parts = ("regular",) if family == "REGULAR" else ("selection", "combo")
    if any(not isinstance(definition[k], str) or not definition[k].strip() for k in parts):
        if family == "REGULAR":
            raise OptimizationError("Regular source expression is unavailable")
        raise OptimizationError("Super source expressions are unavailable")
    return family, source_region


def require_source_unchanged(source, expected_sha):
    """A performance refresh is allowed. Missing proof or definition drift blocks delivery."""
    if not source or not expected_sha or source_properties_digest(source) != expected_sha:
        raise TaskStorageError("OPTIMIZATION_SOURCE_CHANGED")


def validate_experiment(proposal, source, evidence):
    """Only accept an actual variant with a testable change grounded in the frozen input."""
    definition = source_properties(source)
    parts = {"expression": "regular"} if source["type"] == "REGULAR" else {
        "selection": "selection", "combo": "combo"}
    if all(proposal[k].strip() == definition[field].strip() for k, field in parts.items()):
        raise OptimizationError("Optimization requires a changed definition")

    def descriptions(items):
        return isinstance(items, list) and items and all(isinstance(x, str) and x.strip() for x in items)

    experiment = proposal.get("experiment")
    if (not descriptions(proposal.get("changes")) or not isinstance(experiment, dict)
            or experiment.get("target_category") not in ("performance", "correlation", "robustness", "investigate")):
        raise OptimizationError("Optimization changes and experiment required")
    available = {"source_alpha"}
    if any(evidence["source_diagnosis"].values()):
        available.add("source_diagnosis")
    if evidence.get("prior_optimization_findings"):
        available.add("prior_optimization_findings")
    if evidence.get("advisory_feedback"):
        available.add("optimization_feedback")
    refs = experiment.get("evidence_refs")
    if not descriptions(refs) or not set(refs) <= available:
        raise OptimizationError("Optimization must cite available evidence")
    for key in ("expected_effect", "acceptable_tradeoffs", "falsification"):
        value = experiment.get(key)
        if not ((isinstance(value, str) and value.strip()) or descriptions(value)):
            raise OptimizationError(f"Optimization experiment requires {key}")
