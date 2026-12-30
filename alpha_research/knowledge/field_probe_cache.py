"""Stable identities and conditions for diagnostic probe reuse."""

from alpha_research.state.fingerprint import fingerprint_json

PROBE_CONTRACT = "field_probe_v1"
_DYNAMIC = {"coverage", "dateCoverage", "zeroFraction", "alphaCount", "userCount", "valueScore"}


def probe_cache_scope(context):
    scope = context.scope
    if getattr(context, "field_diagnostics_contract", None) == "field_diagnostics_v3":
        return {key: scope[key] for key in ("region", "delay", "universe")}
    return scope


def probe_field_definition(field):
    """Exactly the source definition already bound by probe identities."""
    return {key: value for key, value in field.items() if key not in _DYNAMIC}


def probe_identity(*, account, dataset, scope, field, probe, settings, operator_catalog,
                   operator_definitions_sha256=None, shared_scope=False):
    definition = probe_field_definition(field)
    if shared_scope:
        scope = {key: scope[key] for key in ("region", "delay", "universe")}
    return {"contract": "field_probe_v2" if shared_scope else PROBE_CONTRACT, "account_namespace": account,
            "platform_origin": "https://api.worldquantbrain.com",
            "dataset_id": dataset, "scope": scope, "field_id": field["id"],
            "field_definition_sha256": fingerprint_json(definition),
            "dimension": probe["dimension"], "parameter": probe["parameter"],
            "adapter": probe["adapter"], "expression": probe["expression"],
            "settings": settings,
            "operator_definitions_sha256": (operator_definitions_sha256
                if operator_definitions_sha256 is not None else fingerprint_json(operator_catalog))}


def probe_condition(*, account, dataset, field, probe, settings, operators, ttl_days, operator_digest=None):
    """The exact identity, field definition and plan used by both preview and claim."""
    identity = probe_identity(account=account, dataset=dataset, field=field, scope=settings,
                              probe=probe, settings=settings, operator_catalog=operators, shared_scope=True,
                              operator_definitions_sha256=operator_digest)
    doc = {k: probe.get(k) for k in ("dimension", "parameter", "adapter", "expression",
                                     "method", "window_key", "unit_name", "sample_key")}
    if doc["adapter"] is None and field["type"] == "MATRIX":
        doc["adapter"] = "matrix"
    doc.update(parameters=probe.get("parameters", {}), field_id=field["id"], settings_sha=fingerprint_json(settings),
               operator_sha=identity["operator_definitions_sha256"], ttl_days=ttl_days)
    return fingerprint_json(identity), identity["field_definition_sha256"], doc
