class SimulationReadbackError(ValueError):
    """The platform response does not prove a complete simulation result."""

def valid_single_readback(rows, *, source_alpha_id=None):
    """Validate the result identity before settling a non-idempotent Intent."""
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict):
        return False
    row = rows[0]
    alpha_id = row.get("alpha_id")
    details = row.get("details")
    return (
        isinstance(alpha_id, str)
        and bool(alpha_id.strip())
        and alpha_id != source_alpha_id
        and row.get("success") is not False
        and isinstance(details, dict)
        and details.get("id", alpha_id) == alpha_id
    )
