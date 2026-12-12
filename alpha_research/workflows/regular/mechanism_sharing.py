"""Explicit, account-bound publication of settled mechanism research."""
import re
from pathlib import Path

from alpha_research.state.filesystem import LocalFileSystem as FS
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.mock_workspace import marker_path
from alpha_research.state.store import atomic_write_json, read_json, file_sha256
from alpha_research.state.task_workspace import task_identity
from alpha_research.state.workspaces import WorkspaceRegistry
from alpha_research.workflows.regular.batch_repository import BatchRepository

EXPORT_KIND = "verified_mechanism_batch_v1"
TASK_SCAN_LIMIT = 64
EXPORT_SCAN_LIMIT = 24
_BATCH = re.compile(r"[0-9]{8}_[0-9]{6}_[0-9a-f]{8}")


def _namespace(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _safe(path, root):
    return (path.is_relative_to(root) and FS.resolve(path) == path
            and not any(FS.path(item).is_symlink() for item in (path, *path.parents)))


def _active_owner(owner):
    task_file = owner.directory / "task.json"
    mock = marker_path(owner.root)
    if (owner.layout != "isolated" or not _safe(task_file, owner.directory)
            or FS.path(mock).exists() or FS.path(mock).is_symlink()):
        return False
    task = read_json(task_file)
    return isinstance(task, dict) and task.get("task_id") == owner.task_id and not task.get("deleted_at")


def managed_owner(batch_dir):
    path = FS.logical(Path(batch_dir).absolute())
    if len(path.parents) < 6 or path.parents[4].name != "runs" or not _BATCH.fullmatch(path.name):
        return None
    try:
        identity = task_identity(path.parents[5])
        if identity is None:
            return None
        root, task_id = identity
        owner = WorkspaceRegistry(root).load(task_id)
        if _active_owner(owner) and _safe(path, owner.root / "runs") and owner.owns(path):
            return owner
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return None


def capture_memory_namespace(batch_dir, gateway):
    owner = managed_owner(batch_dir)
    reader = getattr(gateway, "research_memory_identity", None)
    if owner is None or not callable(reader):
        return None
    try:
        result = reader()
    except (OSError, ValueError, RuntimeError):
        return None
    if (isinstance(result, dict) and result.get("task_id") == owner.task_id
            and _namespace(result.get("account_namespace"))):
        return result["account_namespace"]
    return None


def _scope_key(context):
    return fingerprint_json({"dataset_id": context.dataset_id, "scope": context.scope,
                             "research_type": context.research_type})


def _exports(owner, context):
    return (owner.root / "knowledge" / "mechanism_exports"
            / context.memory_account_namespace / _scope_key(context))


def _manifest(owner, batch, record):
    context = batch.context
    return {"schema_version": 1, "kind": EXPORT_KIND, "task_id": owner.task_id,
            "account_namespace": context.memory_account_namespace,
            "scope_key": _scope_key(context), "research_id": context.research_id,
            "batch_ref": context.batch_dir.relative_to(owner.root).as_posix(),
            "context_sha256": fingerprint_json(context.to_record()),
            "plan_sha256": batch.field_plan_sha256, "results_sha256": batch.results_sha256,
            "memory_sha256": fingerprint_json(record)}


def _verified_account_children(owner, context, result):
    binding = context.platform_binding
    if not all(re.fullmatch(r"[A-Za-z0-9_-]+", v) for v in (binding.case_key, binding.run_id)):
        return False
    platform = (owner.root / "state" / "platform" / "cases" / binding.case_key
                / "sessions" / binding.run_id / "batches")
    children = result.get("child_batches")
    if not isinstance(children, list) or not children:
        return False
    for row in children:
        child = Path(row["batch_dir"])
        if (child.parent != context.batch_dir / "execution" or not _safe(child, context.batch_dir)
                or not _BATCH.fullmatch(child.name)):
            return False
        output = platform / (child.name + "_production.json")
        marker_path_ = output.with_suffix(".post_started.json")
        progress_path = output.with_suffix(".progress.json")
        request_path = output.with_suffix(".request.json")
        admission_path = output.with_suffix(".admission.json")
        if any(not _safe(path, owner.root) or not FS.path(path).is_file()
               for path in (output, marker_path_, progress_path, request_path, admission_path)):
            return False
        marker, progress = read_json(marker_path_), read_json(progress_path)
        if (not isinstance(marker, dict) or not isinstance(progress, dict)
                or marker.get("task_id") != owner.task_id
                or marker.get("account_namespace") != context.memory_account_namespace
                or progress.get("status") != "COMPLETE"
                or marker.get("request_sha256") != progress.get("request_sha256")
                or marker.get("receipt_sha256") != progress.get("receipt_sha256")
                or file_sha256(request_path) != progress.get("request_sha256")
                or file_sha256(admission_path) != progress.get("receipt_sha256")
                or file_sha256(output) != progress.get("output_sha256")):
            return False
        if read_json(output) != BatchRepository(child).production_receipt().rows:
            return False
    return True


def publication_valid(owner, batch, record, result, manifest):
    context = batch.context
    return (managed_owner(context.batch_dir) == owner
            and _namespace(context.memory_account_namespace)
            and batch.result_status == "complete" and batch.attribution_status == "complete"
            and not record.get("unverified_child_refs")
            and any(row.get("observations") for row in record.get("experiments", []))
            and manifest == _manifest(owner, batch, record)
            and (result.get("mechanism_memory") or {}).get("sha256") == manifest["memory_sha256"]
            and _verified_account_children(owner, context, result))


def publish_reference(batch, record, result):
    owner = managed_owner(batch.context.batch_dir)
    if owner is None or not _namespace(batch.context.memory_account_namespace):
        return False
    manifest = _manifest(owner, batch, record)
    if not publication_valid(owner, batch, record, result, manifest):
        return False
    path = _exports(owner, batch.context) / (batch.context.batch_dir.name + ".json")
    if not _safe(path, owner.root):
        return False
    atomic_write_json(path, manifest)
    return True


def published_sources(context):
    """Read explicit publications only, not other tasks' raw run directories."""
    owner = managed_owner(context.batch_dir)
    if owner is None or not _namespace(context.memory_account_namespace):
        return []
    try:
        owners = sorted(WorkspaceRegistry(owner.shared_root).list(),
                        key=lambda item: item.task_id, reverse=True)
    except (OSError, ValueError, TypeError, KeyError):
        return []
    found = []
    for other in [item for item in owners if item.task_id != owner.task_id][:TASK_SCAN_LIMIT]:
        if not _active_owner(other):
            continue
        directory = _exports(other, context)
        if not _safe(directory, other.root) or not FS.path(directory).is_dir():
            continue
        for path in sorted(FS.glob(directory, "*.json"), key=lambda item: item.name,
                           reverse=True)[:EXPORT_SCAN_LIMIT]:
            if not _safe(path, directory):
                continue
            manifest = read_json(path)
            if (not isinstance(manifest, dict) or manifest.get("kind") != EXPORT_KIND
                    or manifest.get("task_id") != other.task_id
                    or manifest.get("account_namespace") != context.memory_account_namespace
                    or manifest.get("scope_key") != _scope_key(context)
                    or not isinstance(manifest.get("batch_ref"), str)):
                continue
            relative = Path(manifest["batch_ref"])
            if relative.is_absolute() or ".." in relative.parts or relative.as_posix() != manifest["batch_ref"]:
                continue
            source = other.root / relative
            if (path.name != source.name + ".json" or not _safe(source, other.root / "runs")
                    or managed_owner(source) != other or not FS.path(source).is_dir()):
                continue
            found.append((source, manifest, other))
    return sorted(found, key=lambda item: item[0].name, reverse=True)[:EXPORT_SCAN_LIMIT]
