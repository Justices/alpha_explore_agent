"""Parameterized row access for the research unit of work. Identifiers are application owned."""

import re

from . import Statement

KEYS = {
    "project": ("project_id",),
    "platform_account": ("account_id",),
    "platform_scope": ("scope_id",),
    "platform_simulation_setting": ("setting_id",),
    "platform_dataset": ("dataset_key",),
    "platform_field": ("dataset_key", "field_id"),
    "platform_operator": ("account_id", "operator_name", "definition_sha"),
    "platform_theme": ("account_id", "theme_id"),
    "evidence_blob": ("account_id", "retention_key", "bytes_sha"),
    "research_evidence": ("account_id", "evidence_id"),
    "evidence_member": ("account_id", "evidence_id", "member_key"),
    "research_task": ("account_id", "task_id"),
    "research_plan": ("account_id", "plan_id"),
    "plan_target": ("account_id", "plan_id", "position"),
    "task_execution": ("account_id", "launch_id"),
    "research_run": ("account_id", "research_id"),
    "dataset_subtask": ("account_id", "subtask_id"),
    "research_combination": ("account_id", "research_id", "combination_id"),
    "research_case": ("account_id", "case_id"),
    "research_batch": ("account_id", "batch_id"),
    "optimization_branch": ("account_id", "branch_id"),
    "research_item": ("account_id", "item_id"),
    "item_dependency": ("account_id", "item_id", "depends_on"),
    "model_call": ("account_id", "call_id"),
    "simulation_intent": ("account_id", "unit_id"),
    "research_expression": ("account_id", "expression_id"),
    "expression_field": ("account_id", "expression_id", "field_id"),
    "submission_attempt": ("account_id", "attempt_id"),
    "backtest_fingerprint": ("account_id", "domain_key", "contract", "fingerprint"),
    "alpha_result": ("account_id", "result_id"),
    "alpha_review": ("account_id", "result_id", "review_no"),
    "review_peer": ("account_id", "review_id", "peer_alpha_id"),
    "research_event": ("account_id", "event_id"),
    "data_profile": ("account_id", "profile_id"),
    "profile_publication": ("account_id", "key_sha", "publication_no"),
    "profile_relation": ("account_id", "relation_id"),
    "probe_observation": ("account_id", "observation_id"),
}
PROJECTIONS = {
    "platform_catalog", "catalog_member", "current_scope_options", "current_dataset", "current_field_profile",
    "visible_run", "case_scope", "admitted_target", "pending_capacity", "task_summary", "combination_progress",
    "model_usage", "assessment_history", "alpha_latest",
}
EVIDENCE_FIELDS = (
    "account_id", "evidence_id", "project_id", "owner_kind", "owner_id", "usage_key", "kind",
    "contract", "bytes_sha", "parent_id", "source_sha", "definition_sha", "canonical_sha",
    "observed_at", "saved_at", "provenance", "source_catalog_id", "query_sha", "instrument_type",
    "region", "delay", "universe", "dataset_id", "selection_mode", "source_count", "member_count",
)
JSON_FIELDS = {
    ("research_evidence", "provenance"),
    ("research_run", "config"),
    ("research_batch", "outcome"),
    ("research_item", "details"),
    ("model_call", "session_info"),
    ("model_call", "receipt"),
    ("research_expression", "declaration"),
    ("submission_attempt", "receipt"),
    ("alpha_result", "metrics"),
    ("alpha_review", "audit"),
    ("research_event", "details"),
    ("data_profile", "content"),
    ("profile_relation", "metadata"),
    ("probe_observation", "parameters"),
}
COMPOSITES = {
    ("platform_dataset", "research_papers"): "research_paper",
    ("platform_theme", "recommended_articles"): "research_paper",
    ("platform_theme", "recommended_datasets"): "dataset_ref",
}
CLOCK = Statement("SELECT clock_timestamp() AS instant")
LOCK_ACCOUNT = Statement("SELECT pg_advisory_xact_lock(hashtext('ar.write'), hashtext(%s::text))")
LOCK_PROJECT = Statement("SELECT pg_advisory_xact_lock(hashtext('ar.manual'), hashtext(%s::text))")
RUNTIME_OWNER = Statement("""
    SELECT count(*) > 0 AS present, coalesce(bool_or(pid=pg_backend_pid()),false) AS mine
      FROM pg_locks WHERE locktype='advisory' AND granted AND objsubid=1 AND mode='ExclusiveLock'
      AND database=(SELECT oid FROM pg_database WHERE datname=current_database())
      AND classid::bigint=(hashtextextended(%s::text,0)>>32 & 4294967295)
      AND objid::bigint=(hashtextextended(%s::text,0) & 4294967295)
""")
SAVE_BLOB = Statement("""
    INSERT INTO ar.evidence_blob(account_id,retention_key,bytes_sha,body,byte_count)
    VALUES(%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING
""")
BODIES = Statement("""
    SELECT evidence_id,body,bytes_sha FROM ar.evidence_payload
    WHERE account_id=%s AND evidence_id=ANY(%s::uuid[])
""")


def _name(value):
    if not re.fullmatch(r"[a-z][a-z0-9_]*", value):
        raise ValueError("Invalid column")
    return '"' + value + '"'


def _source(table):
    if table not in KEYS and table not in PROJECTIONS:
        raise ValueError("Unknown relation")
    return "ar." + table


def _where(table, keys):
    terms, values = [], []
    for name, value in keys.items():
        field = _name(name)
        if value is None:
            terms.append(field + " IS NULL")
        elif isinstance(value, (list, tuple, set, frozenset)):
            terms.append(field + " IN (" + ",".join(["%s"] * len(value)) + ")" if value else "false")
            values.extend(value)
        else:
            terms.append(field + "=%s")
            values.append(value)
    return " AND ".join(terms) or "true", tuple(values)


def select(table, keys, columns=None, *, limit=None):
    source = _source(table)
    cols = ",".join(map(_name, columns)) if columns else "*"
    if columns is None:
        composite = [k for t, k in COMPOSITES if t == table]
        if table == "current_dataset":
            composite = ["research_papers"]
        cols += "".join(f",to_jsonb({_name(k)}) AS {_name(k)}" for k in composite)
    filters, params = _where(table, keys)
    text = f"SELECT {cols} FROM {source} WHERE {filters}"
    if limit is not None:
        text += " LIMIT %s"
        params += (limit,)
    return Statement(text), params


def _parameter(table, field):
    if (table, field) in JSON_FIELDS:
        return "%s::jsonb"
    composite = COMPOSITES.get((table, field))
    if composite:
        return f"(SELECT array_agg(v) FROM jsonb_populate_recordset(NULL::ar.{composite},%s::jsonb) v)"
    return "%s"


def insert(table, fields, *, returning=True):
    cols = ",".join(map(_name, fields))
    params = ",".join(_parameter(table, field) for field in fields)
    suffix = " RETURNING *" if returning else ""
    if returning and table == "project":
        suffix = " RETURNING project_id,project_key"
    return Statement(f"INSERT INTO {_source(table)} ({cols}) VALUES ({params}){suffix}")


def update(table, keys, fields, returning=None):
    where, values = _where(table, keys)
    assignments = ",".join(_name(f) + "=" + _parameter(table, f) for f in fields)
    cols = ",".join(map(_name, returning)) if returning else "*"
    return Statement(f"UPDATE {_source(table)} SET {assignments} WHERE {where} RETURNING {cols}"), values


def delete(table, keys):
    where, params = _where(table, keys)
    return Statement(f"DELETE FROM {_source(table)} WHERE {where}"), params
