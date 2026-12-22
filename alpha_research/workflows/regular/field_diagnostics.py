def measured_contract(context):
    return getattr(context, "field_diagnostics_contract", None) in ("field_diagnostics_v2", "field_diagnostics_v3")
