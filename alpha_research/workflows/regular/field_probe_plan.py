"""Deterministic six-dimensional diagnostic plans; no model or HTTP calls."""
import json
from functools import lru_cache

from alpha_research.domain.field_diagnostics import condition_key, has_coverage, target_key, templates
from alpha_research.expressions.validator import validate
from alpha_research.knowledge.field_probe_cache import (
    probe_cache_scope, probe_field_definition, probe_identity, valid_observation,
)
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.domain.field_probe_policy import MAX_PROBES_PER_FIELD
from alpha_research.workflows.regular.contracts import platform_settings
from alpha_research.workflows.regular.errors import BatchRecoveryRequired

PLAN_CONTRACT = "deterministic_field_probes_v1"
DEFAULT_POLICY = {"max_probes": 0, "production_reserve": 3, "ttl_days": 7}


def diagnostic_policy(raw=None, *, diagnostic_only=False):
    if raw is None:
        return dict(DEFAULT_POLICY)
    if not isinstance(raw, dict) or set(raw) - set(DEFAULT_POLICY):
        raise ValueError("invalid field diagnostics configuration")
    value = {**DEFAULT_POLICY, **raw}
    for key, low, high in (("max_probes", 0, 2400), ("production_reserve", 0 if diagnostic_only else 1, 2400), ("ttl_days", 1, 365)):
        if type(value[key]) is not int or not low <= value[key] <= high:
            raise ValueError("invalid field diagnostics " + key)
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


def _fill_selection(context, entries):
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


def build_plan(context, repository, owner, *, remaining=None, duplicate=None):
    policy = context.field_diagnostic_policy
    allowance = policy["max_probes"]
    if remaining is not None:
        allowance = min(allowance, max(0, remaining - policy["production_reserve"]))
    settings = platform_settings(context.scope, probe=True)
    platform_ready = ("NONE" in context.scope.get("_supported_neutralizations", [])
                      and settings.get("nan_handling") == "OFF")
    probes, reused, skipped = [], [], []
    fields = {row["id"]: row for row in context.fields}
    entries = candidates(context)
    allowed = _fill_selection(context, entries)
    previous = repository.previous_conditions(context.fields[0], owner=owner) if allowed is not None else set()
    for probe, supported in entries:
        identity = probe["probe_identity"]
        hit = repository.lookup(identity, ttl_days=policy["ttl_days"])
        if hit is not None:
            reused.append({"probe_key": probe["probe_key"], "record": hit})
            continue
        status = None
        if probe["dimension"] == "nominal_coverage" and has_coverage(fields[probe["field_id"]]):
            status = "CATALOG_ONLY"
        elif (probe["dimension"], probe["parameter"]) in previous:
            status = "PREVIOUSLY_TESTED"
        elif allowed is not None and probe["probe_key"] not in allowed:
            status = "NOT_REQUESTED"
        elif not supported or not platform_ready:
            status = "UNSUPPORTED"
        elif len(probes) >= allowance:
            status = "BUDGET_SKIPPED"
        elif duplicate is not None and duplicate(probe["expression"], settings):
            status = "DUPLICATE_UNRESOLVED"
        else:
            claim, after = repository.claim_or_lookup(identity, owner, ttl_days=policy["ttl_days"])
            if claim == "cached":
                reused.append({"probe_key": probe["probe_key"], "record": after})
                continue
            if claim == "pending":
                status = "CLAIM_PENDING"
        if status:
            skipped.append({"probe_key": probe["probe_key"], "field_id": probe["field_id"],
                            "dimension": probe["dimension"], "parameter": probe["parameter"],
                            "adapter": probe["adapter"], "status": status})
        else:
            probes.append(probe)
    return {"core_fields": [row["id"] for row in context.fields], "probes": probes,
            "reason": "deterministic six-dimensional cache-first field diagnostics",
            "selection_source": PLAN_CONTRACT, "reused_observations": reused,
            "skipped_observations": skipped, "policy": policy}


def validate_plan(context, plan):
    if (not isinstance(plan, dict) or plan.get("selection_source") != PLAN_CONTRACT
            or plan.get("core_fields") != [row["id"] for row in context.fields]
            or plan.get("policy") != context.field_diagnostic_policy):
        raise BatchRecoveryRequired("deterministic diagnostic plan identity changed")
    entries = candidates(context)
    allowed = _fill_selection(context, entries)
    expected = {p["probe_key"]: (p, supported) for p, supported in entries}
    skip_reasons = {"UNSUPPORTED", "BUDGET_SKIPPED", "DUPLICATE_UNRESOLVED", "CLAIM_PENDING", "CATALOG_ONLY"}
    if allowed is not None:
        skip_reasons.update({"PREVIOUSLY_TESTED", "NOT_REQUESTED"})
    platform_ready = ("NONE" in context.scope.get("_supported_neutralizations", [])
                      and platform_settings(context.scope, probe=True).get("nan_handling") == "OFF")
    seen = set()
    fields = {row["id"]: row for row in context.fields}
    for kind in ("probes", "reused_observations", "skipped_observations"):
        rows = plan.get(kind)
        if not isinstance(rows, list):
            raise BatchRecoveryRequired("diagnostic plan coverage missing")
        for row in rows:
            key = row.get("probe_key") if isinstance(row, dict) else None
            if key not in expected or key in seen:
                raise BatchRecoveryRequired("diagnostic plan contains unknown or duplicate probe")
            seen.add(key)
            probe, supported = expected[key]
            catalog_only = probe["dimension"] == "nominal_coverage" and has_coverage(fields[probe["field_id"]])
            if kind == "probes":
                if row != probe or not supported or not platform_ready:
                    raise BatchRecoveryRequired("deterministic probe differs from validated template")
                if allowed is not None and (key not in allowed or catalog_only):
                    raise BatchRecoveryRequired("probe outside confirmed field supplement")
            if kind == "reused_observations" and not valid_observation(row.get("record"), probe["probe_identity"]):
                raise BatchRecoveryRequired("cached diagnostic evidence changed")
            if kind == "skipped_observations" and (
                    any(row.get(k) != probe[k] for k in ("field_id", "dimension", "parameter", "adapter"))
                    or row.get("status") not in skip_reasons
                    or (row.get("status") == "NOT_REQUESTED" and key in allowed)
                    or (row.get("status") == "CATALOG_ONLY" and not catalog_only)):
                raise BatchRecoveryRequired("diagnostic skip evidence changed")
    if seen != set(expected) or len(plan["probes"]) > context.field_diagnostic_policy["max_probes"]:
        raise BatchRecoveryRequired("diagnostic plan coverage or allowance changed")
    return expected
