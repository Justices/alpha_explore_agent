"""Freeze catalog facts and verified diagnostic observations before model work."""
from alpha_research.knowledge.field_profiles import CONTRACT, FieldProfileRepository, catalog_profile
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.project_layout import ProjectLayout
from alpha_research.state.store import atomic_write_json, read_json
from alpha_research.state.task_workspace import task_identity
from alpha_research.workflows.regular.errors import BatchRecoveryRequired
from alpha_research.workflows.regular.mechanism_sharing import managed_owner
from alpha_research.progress import write_pipeline_progress
from alpha_research.state.sealed import seal_state, is_sealed_state
from alpha_research.state.store import file_sha256
from alpha_research.knowledge.field_probe_cache import valid_observation
from alpha_research.workflows.regular.field_probe_plan import validate_plan
from alpha_research.workflows.regular.field_probe_execution import collect_verified


def measured_contract(context):
    return getattr(context, "field_diagnostics_contract", None) in ("field_diagnostics_v2", "field_diagnostics_v3")


def _parent_context(context):
    if getattr(context, "execution_group", None) is None:
        return context
    from alpha_research.workflows.regular.batch_repository import BatchRepository
    parent = BatchRepository(context.batch_dir.parent.parent).load_context()
    if (parent.research_id != context.research_id or parent.scope != context.scope
            or parent.memory_account_namespace != context.memory_account_namespace):
        raise BatchRecoveryRequired("child diagnostic identity changed")
    return parent


def _path(context):
    return context.batch_dir / "field_diagnostics_profile.json"


def _record(context):
    return {"contract": CONTRACT, "research_id": context.research_id,
            "dataset_id": context.dataset_id, "scope": context.scope,
            "account_namespace": context.memory_account_namespace,
            "fields_sha256": fingerprint_json(context.fields),
            "profiles": [catalog_profile(field) for field in context.fields]}


def prepare_field_diagnostics(context):
    if measured_contract(context):
        return load_field_diagnostics(context)
    if getattr(context, "field_diagnostics_contract", None) != CONTRACT:
        return None
    path = _path(context)
    if path.exists() or path.is_symlink():
        return load_field_diagnostics(context)
    owner = managed_owner(context.batch_dir)
    if owner is None:
        raise BatchRecoveryRequired("field profile account workspace is unavailable")
    root, _ = task_identity(owner.root)
    repository = FieldProfileRepository(ProjectLayout.discover().catalog_root(root),
        account_namespace=context.memory_account_namespace, dataset_id=context.dataset_id,
        scope=context.scope)
    record = _record(context)
    hits = 0
    refs = []
    for field in context.fields:
        profile, digest, hit = repository.get_or_create(field)
        refs.append({"field_id": profile["field_id"], "sha256": digest})
        hits += int(hit)
    record["shared_profiles"] = refs
    atomic_write_json(path, record)
    write_pipeline_progress("字段目录画像缓存", phase="field_diagnostics_cache",
        workflow="ppa" if context.research_type == "PPA" else "regular",
        metrics={"fields": len(refs), "cache_hits": hits,
                 "cache_misses": len(refs) - hits, "diagnostic_probes": 0})
    return record


def load_field_diagnostics(context):
    if measured_contract(context):
        return _load_measured(_parent_context(context))
    if getattr(context, "field_diagnostics_contract", None) != CONTRACT:
        return None
    context = _parent_context(context)
    path = _path(context)
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise BatchRecoveryRequired("field profile path is untrusted")
    saved = read_json(path)
    expected = _record(context)
    if not isinstance(saved, dict) or any(saved.get(k) != v for k, v in expected.items()):
        raise BatchRecoveryRequired("frozen field profile differs from captured catalog")
    refs = saved.get("shared_profiles")
    if not isinstance(refs, list) or len(refs) != len(context.fields):
        raise BatchRecoveryRequired("field profile references are incomplete")
    identity = {"contract": CONTRACT, "account_namespace": context.memory_account_namespace,
                "dataset_id": context.dataset_id, "scope": context.scope}
    for ref, field, profile in zip(refs, context.fields, expected["profiles"]):
        digest = fingerprint_json({"identity": identity, "source_sha256": fingerprint_json(field),
                                   "profile": profile})
        if ref != {"field_id": field["id"], "sha256": digest}:
            raise BatchRecoveryRequired("frozen field profile reference changed")
    return saved


def project_field_diagnostics(context, fields=None):
    record = load_field_diagnostics(context)
    if record is None:
        return {}
    return {"field_diagnostics": [row for row in record["profiles"]
                                  if fields is None or row["field_id"] in fields]}

def _locked_plan(context):
    from alpha_research.workflows.regular.batch_repository import BatchRepository
    path = context.batch_dir / "probe_plan.json"
    digest = BatchRepository(context.batch_dir).get().probe_plan_sha256
    if digest is None or file_sha256(path) != digest:
        raise BatchRecoveryRequired("locked field diagnostic plan changed")
    plan = read_json(path)
    return plan, digest


def _measured_profiles(context, plan, measurements):
    expected = validate_plan(context, plan)
    records = {}
    for item in measurements:
        key = item["probe_key"]
        if key in records or key not in expected or not valid_observation(item["record"], expected[key][0]["probe_identity"]):
            raise BatchRecoveryRequired("field diagnostic observation identity changed")
        records[key] = item["record"]
    selected = {p["probe_key"] for p in plan["probes"] + plan["reused_observations"]}
    if set(records) != selected:
        raise BatchRecoveryRequired("field diagnostic readback coverage incomplete")
    for item in plan["reused_observations"]:
        if records[item["probe_key"]] != item["record"]:
            raise BatchRecoveryRequired("frozen reused diagnostic observation changed")
    profiles = {field["id"]: catalog_profile(field) for field in context.fields}
    for key, record in records.items():
        probe = expected[key][0]
        dimension = profiles[probe["field_id"]]["diagnostics"][probe["dimension"]]
        dimension.setdefault("observations", []).append({
            "parameter": probe["parameter"], "adapter": probe["adapter"],
            "status": record["status"], "counts": record["counts"],
            "observed_at": record["observed_at"], "source_sha256": fingerprint_json(record),
            "limit": "portfolio-mask counts, not raw field statistics or proven publication timing"})
        if record["status"] == "PARTIAL":
            dimension["status"] = "PARTIAL"
    for item in plan["skipped_observations"]:
        dimension = profiles[item["field_id"]]["diagnostics"][item["dimension"]]
        reasons = dimension.setdefault("unmeasured_reasons", [])
        if item["status"] not in reasons:
            reasons.append(item["status"])
    return list(profiles.values())


def finalize_field_probes(context, plan, simulation):
    path = _path(context)
    if path.exists() or path.is_symlink():
        return _load_measured(context)
    locked, plan_sha = _locked_plan(context)
    if locked != plan:
        raise BatchRecoveryRequired("diagnostic plan changed before profile freeze")
    measurements = collect_verified(context, plan, simulation)
    profiles = _measured_profiles(context, plan, measurements)
    owner = managed_owner(context.batch_dir)
    if owner is None:
        raise BatchRecoveryRequired("field profile workspace is unavailable")
    root, _ = task_identity(owner.root)
    repository = FieldProfileRepository(ProjectLayout.discover().catalog_root(root),
        account_namespace=context.memory_account_namespace, dataset_id=context.dataset_id,
        scope=context.scope)
    refs, hits = [], 0
    for field, profile in zip(context.fields, profiles):
        _, digest, hit = repository.get_or_create(field, profile=profile)
        refs.append({"field_id": field["id"], "sha256": digest})
        hits += int(hit)
    record = {**_record(context), "contract": context.field_diagnostics_contract,
              "probe_plan_sha256": plan_sha, "measurements": measurements,
              "profiles": profiles, "shared_profiles": refs}
    atomic_write_json(path, seal_state(record))
    write_pipeline_progress("六维字段画像已封存（含未测状态）", phase="field_diagnostics_cache",
        workflow="ppa" if context.research_type == "PPA" else "regular",
        metrics={"fields": len(profiles), "cache_hits": len(plan["reused_observations"]),
                 "cache_misses": len(plan["probes"]) + sum(row["status"] != "CATALOG_ONLY" for row in plan["skipped_observations"]),
                 "diagnostic_probes": len(plan["probes"]), "profile_cache_hits": hits,
                 "catalog_only": sum(row["status"] == "CATALOG_ONLY" for row in plan["skipped_observations"]),
                 "diagnostic_skipped": sum(row["status"] != "CATALOG_ONLY" for row in plan["skipped_observations"])})
    return _load_measured(context)


def _load_measured(context):
    path = _path(context)
    if any(p.is_symlink() for p in (path, *path.parents)):
        raise BatchRecoveryRequired("field diagnostics profile path is untrusted")
    record = read_json(path)
    plan, plan_sha = _locked_plan(context)
    expected = _record(context)
    if (not isinstance(record, dict) or not is_sealed_state(record)
            or record.get("contract") != context.field_diagnostics_contract
            or record.get("probe_plan_sha256") != plan_sha
            or any(record.get(k) != v for k, v in expected.items() if k not in ("contract", "profiles"))
            or not isinstance(record.get("measurements"), list)):
        raise BatchRecoveryRequired("frozen diagnostic profile evidence changed")
    profiles = _measured_profiles(context, plan, record["measurements"])
    identity = {"contract": CONTRACT, "account_namespace": context.memory_account_namespace,
                "dataset_id": context.dataset_id, "scope": context.scope}
    refs = [{"field_id": f["id"], "sha256": fingerprint_json({
        "identity": identity, "source_sha256": fingerprint_json(f), "profile": p})}
            for f, p in zip(context.fields, profiles)]
    if record.get("profiles") != profiles or record.get("shared_profiles") != refs:
        raise BatchRecoveryRequired("frozen diagnostic profile references changed")
    return record
