"""Reconstruct the next authorized diagnostic conditions from the current catalog, without dispatch."""

from types import SimpleNamespace

from alpha_research.application.database_proposals import regular_settings
from alpha_research.domain.field_diagnostics import condition_key, target_key
from alpha_research.knowledge.field_probe_cache import probe_condition
from alpha_research.simulation.cache import BacktestCache
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.simulation.platform_cache import cache_record, submission_key
from alpha_research.simulation.settings import to_platform_settings
from alpha_research.workflows.regular.field_probe_plan import candidates, diagnostic_policy


def diagnostic_conditions(account, scope, dataset, fields, *, config, options, operators):
    if not fields or scope["delay"] != 1 or not operators or not options.get("simulation_settings_schema"):
        return []
    settings = regular_settings(config, "Field diagnostic preparation", SimpleNamespace(identity=None),
                                dict(scope, dataset_id=dataset), {"settings": options}, diagnostic=True)
    ttl_days = diagnostic_policy(config.get("field_diagnostics"), diagnostic_only=True)["ttl_days"]
    context = SimpleNamespace(scope=settings, fields=fields, dataset_id=dataset, memory_account_namespace=account,
                              operators={row["name"] for row in operators}, operator_catalog=operators,
                              field_diagnostics_contract="field_diagnostics_v3")
    index = {f["id"]: f for f in fields}
    targets = {name: target_key(account, scope, dataset, f) for name, f in index.items()}
    result = []
    operator_digest = fingerprint_json(operators)
    for probe, supported in candidates(context):
        name = probe["field_id"]
        condition, definition, doc = probe_condition(account=account, dataset=dataset, field=index[name],
                                                      probe=probe, settings=settings, operators=operators,
                                                      ttl_days=ttl_days, operator_digest=operator_digest)
        payload = {"type": "REGULAR", "settings": to_platform_settings(settings), "regular": probe["expression"]}
        history = BacktestCache.fingerprint(**cache_record(payload))
        result.append({"key": condition_key(targets[name], probe), "condition": condition,
                       "definition": definition, "plan": doc, "supported": supported,
                       "submission": submission_key(payload), "history": f"{history:016x}"})
    return result
