"""Freeze catalog-backed field facts for new managed Regular research.

The measured probe protocol is deliberately not enabled by this first slice.
"""
from alpha_research.knowledge.field_profiles import CONTRACT, FieldProfileRepository, catalog_profile
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.project_layout import ProjectLayout
from alpha_research.state.store import atomic_write_json, read_json
from alpha_research.state.task_workspace import task_identity
from alpha_research.workflows.regular.errors import BatchRecoveryRequired
from alpha_research.workflows.regular.mechanism_sharing import managed_owner
from alpha_research.progress import write_pipeline_progress


def _path(context):
    return context.batch_dir / "field_diagnostics_profile.json"


def _record(context):
    return {"contract": CONTRACT, "research_id": context.research_id,
            "dataset_id": context.dataset_id, "scope": context.scope,
            "account_namespace": context.memory_account_namespace,
            "fields_sha256": fingerprint_json(context.fields),
            "profiles": [catalog_profile(field) for field in context.fields]}


def prepare_field_diagnostics(context):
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
    if getattr(context, "field_diagnostics_contract", None) != CONTRACT:
        return None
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
