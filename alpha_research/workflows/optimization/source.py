"""Immutable source Alpha inspection and snapshot capture."""

from alpha_research.domain.optimization import expression_code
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
    if family == "REGULAR":
        expression = details.get("regular")
        if not isinstance(expression_code(expression), str) or not expression_code(expression).strip():
            raise OptimizationError("Regular source expression is unavailable")
    else:
        super_details = (
            details.get("super") if isinstance(details.get("super"), dict) else {}
        )
        selection = expression_code(
            details.get("selection") or super_details.get("selection")
        )
        combo = expression_code(details.get("combo") or super_details.get("combo"))
        if (
            not isinstance(selection, str)
            or not selection.strip()
            or not isinstance(combo, str)
            or not combo.strip()
        ):
            raise OptimizationError("Super source expressions are unavailable")
    return family, source_region
