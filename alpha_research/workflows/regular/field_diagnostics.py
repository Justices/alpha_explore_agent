def measured_contract(context):
    return getattr(context, "field_diagnostics_contract", None) in ("field_diagnostics_v2", "field_diagnostics_v3")


def project_field_diagnostics(context, fields=None):
    """Project only the observations bound to the supplied research context."""
    rows = getattr(context, "field_diagnostics", None)
    if rows is None:
        if measured_contract(context):
            raise ValueError("captured field diagnostics required")
        return {}
    if not isinstance(rows, list) or not all(isinstance(row, dict) and row.get("field_id") for row in rows):
        raise ValueError("invalid field diagnostics")
    return {"field_diagnostics": [row for row in rows if fields is None or row["field_id"] in fields]}
