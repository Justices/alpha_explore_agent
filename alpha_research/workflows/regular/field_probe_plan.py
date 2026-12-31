"""Deterministic six-dimensional diagnostic plans; no model or HTTP calls."""
import json
from functools import lru_cache

from alpha_research.domain.field_diagnostics import condition_key, target_key, templates
from alpha_research.expressions.validator import validate
from alpha_research.knowledge.field_probe_cache import (
    probe_cache_scope, probe_field_definition, probe_identity,
)
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.domain.field_probe_policy import (
    DEFAULT_DIAGNOSTIC_POLICY as DEFAULT_POLICY, MAX_PROBES_PER_FIELD, valid_probe_ttl,
)
from alpha_research.workflows.regular.contracts import platform_settings
from alpha_research.errors import BatchRecoveryRequired

PLAN_CONTRACT = "deterministic_field_probes_v1"


def diagnostic_policy(raw=None, *, diagnostic_only=False):
    if raw is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(raw, dict) or set(raw) - set(DEFAULT_POLICY):
        raise ValueError("invalid field diagnostics configuration")
    value = {**DEFAULT_POLICY, **raw}
    for key, low, high in (("max_probes", 0, 2400), ("production_reserve", 0 if diagnostic_only else 1, 2400)):
        if type(value[key]) is not int or not low <= value[key] <= high:
            raise ValueError("invalid field diagnostics " + key)
    if not valid_probe_ttl(value["ttl_days"]):
        raise ValueError("invalid field diagnostics ttl_days")
    return value


def _runner_probe(row, identity):
    question = f"Observe {row['dimension']} at {row['parameter']} under diagnostic settings."
    research = {"idea": question, "data_rationale": "Captured field and explicit adapter only.",
                "operator_rationale": "Use a deterministic mask; retain missing samples.",
                "field_relationship": "Single field diagnostic, not a return prediction.",
                "settings_rationale": "Use verified NONE neutralization and zero decay.",
                "expected_behavior": "Read Long/Short counts as approximate portfolio-mask observations.",
                "failure_criterion": "Missing or unverified count mapping remains unknown."}
    return {**row, "probe_identity": identity, "probe_key": fingerprint_json(identity),
            "measures": [row["dimension"]], "question": question,
            "economic_relevance": "Describe data behavior before choosing signal transforms.",
            "expected": research["expected_behavior"], "failure_criterion": research["failure_criterion"],
            "research": research}


def candidates(context):
    # Only canonical inputs enter the bounded memo. Return independent
    # objects because callers persist and extend their own plans.
    # Dynamic screening statistics still determine CATALOG_ONLY in build_plan,
    # but neither they nor production-only settings change a diagnostic template.
    inputs = {"scope": probe_cache_scope(context),
              "settings": platform_settings(context.scope, probe=True),
              "fields": [probe_field_definition(field) for field in context.fields],
              "operators": sorted(context.operators),
              "operator_catalog": context.operator_catalog,
              "dataset_id": context.dataset_id, "account": context.memory_account_namespace,
              "shared_scope": getattr(context, "field_diagnostics_contract", None) == "field_diagnostics_v3"}
    key = json.dumps(inputs, sort_keys=True, ensure_ascii=False, allow_nan=False)
    return json.loads(_candidate_json(key))


@lru_cache(maxsize=8)
def _candidate_json(key):
    inputs = json.loads(key)
    scope, fields = inputs["scope"], inputs["fields"]
    dataset, account = inputs["dataset_id"], inputs["account"]
    settings = inputs["settings"]
    operators = set(inputs["operators"])
    definitions = inputs["operator_catalog"]
    definitions_digest = fingerprint_json(definitions)
    catalog = {f["id"]: {"dataset": dataset, "type": f["type"]} for f in fields}
    entries = []
    for field in fields:
        for index, row in enumerate(templates(field, operators)):
            identity = probe_identity(account=account, dataset=dataset,
                scope=scope, field=field, probe=row, settings=settings,
                operator_catalog=definitions, operator_definitions_sha256=definitions_digest,
                shared_scope=inputs["shared_scope"])
            verdict = validate(row["expression"], dataset, catalog, operators,
                               operator_definitions=definitions)
            supported = (verdict["verdict"] == "PASS" and verdict["fields"] == [field["id"]]
                         and not any(w["code"] == "W_OPERATOR_SIGNATURE_UNVERIFIED" for w in verdict["warnings"]))
            entries.append((index, _runner_probe(row, identity), supported))
    # Cover distinct diagnostic questions before spending a limited budget on
    # additional windows or thresholds for a question already represented.
    # The order does not change probe identities or frozen historical plans.
    first_pass = (0, 1, 2, 5, 8, 11)
    priority = {index: position for position, index in enumerate(
        first_pass + tuple(index for index in range(MAX_PROBES_PER_FIELD) if index not in first_pass))}
    return json.dumps([(probe, supported) for _, probe, supported in
                       sorted(entries, key=lambda entry: priority[entry[0]])],
                      ensure_ascii=False, allow_nan=False)


def fill_selection(context, entries):
    requested = (getattr(context, "field_prestudy", None) or {}).get("missing_probes")
    if requested is None:
        return None
    if len(context.fields) != 1 or len(requested) != context.field_diagnostic_policy["max_probes"]:
        raise BatchRecoveryRequired("field supplement selection changed")
    target = target_key(context.memory_account_namespace, context.scope, context.dataset_id, context.fields[0])
    allowed = {probe["probe_key"] for probe, _ in entries if condition_key(target, probe) in requested}
    if not allowed or len(allowed) != len(requested):
        raise BatchRecoveryRequired("field supplement target or templates changed")
    return allowed
