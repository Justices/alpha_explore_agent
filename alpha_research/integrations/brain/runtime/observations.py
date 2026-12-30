"""Bounded endpoint labels for BRAIN request logs."""
from urllib.parse import urlsplit


def endpoint_kind(path):
    if not isinstance(path, str):
        return "UNKNOWN"
    try:
        parts = urlsplit(path).path.strip("/").split("/")
    except ValueError:
        return "UNKNOWN"
    root = parts[0]
    if root == "simulations":
        return "SIMULATION_STATUS" if len(parts) > 1 else "SIMULATIONS"
    if root == "alphas" and len(parts) > 1:
        if len(parts) > 2:
            if parts[2] == "recordsets":
                return "ALPHA_RECORDSET"
            if parts[2] == "correlations":
                return "ALPHA_CORRELATION"
            return "ALPHA_SUBRESOURCE"
        return "ALPHA_DETAILS"
    if parts[:3] == ["users", "self", "alphas"]:
        return "USER_ALPHAS"
    return {"data-fields": "DATA_FIELDS", "data-sets": "DATASETS", "themes": "THEMES",
            "operators": "OPERATORS", "authentication": "AUTHENTICATION"}.get(root, "OTHER")
