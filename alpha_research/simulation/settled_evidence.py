"""Account-owned settled platform output verification, shared by all workflows."""
from pathlib import Path
import re
from alpha_research.state.store import file_sha256, read_json
from alpha_research.state.filesystem import LocalFileSystem as FS


def settled_platform_evidence(workspace, *, task_id, account_namespace, binding, batch_id, label, rows, strict=True):
    root = Path(workspace)
    if (not all(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]+", value)
                for value in (binding.case_key, binding.run_id))
            or not isinstance(batch_id, str) or not re.fullmatch(r"[0-9]{8}_[0-9]{6}_[0-9a-f]{8}", batch_id)
            or label not in {"production", "super"}):
        raise ValueError("invalid settled evidence identity")
    directory = root / "state/platform/cases" / binding.case_key / "sessions" / binding.run_id / "batches"
    output = directory / (batch_id + "_" + label + ".json")
    paths = {"output": output, "marker": output.with_suffix(".post_started.json"),
             "progress": output.with_suffix(".progress.json"), "request": output.with_suffix(".request.json"),
             "admission": output.with_suffix(".admission.json")}
    if any(not path.is_relative_to(root) or FS.resolve(path) != path
           or not FS.is_symlink_free(path) or not FS.path(path).is_file()
           for path in paths.values()):
        raise ValueError("settled platform evidence unavailable")
    marker, progress = read_json(paths["marker"]), read_json(paths["progress"])
    account = marker.get("account_namespace") if isinstance(marker, dict) else None
    if (not isinstance(account, str) or not re.fullmatch(r"[0-9a-f]{64}", account)
            or (account_namespace is not None and account != account_namespace)
            or not isinstance(progress, dict) or marker.get("task_id") != task_id
            or progress.get("status") != "COMPLETE"
            or marker.get("request_sha256") != progress.get("request_sha256")
            or marker.get("receipt_sha256") != progress.get("receipt_sha256")
            or file_sha256(paths["request"]) != progress.get("request_sha256")
            or file_sha256(paths["admission"]) != progress.get("receipt_sha256")
            or file_sha256(output) != progress.get("output_sha256")
            or read_json(output) != rows):
        raise ValueError("settled platform evidence identity or checksum mismatch")
    request = read_json(paths["request"])
    if strict and (not isinstance(request, dict) or request.get("case_key") != binding.case_key
            or request.get("run_id") != binding.run_id or request.get("batch_id") != batch_id
            or request.get("label") != label):
        raise ValueError("settled platform request identity mismatch")
    return {"account_namespace": account, "request": request,
            "source_refs": {name: {"ref": str(path), "sha256": file_sha256(path)}
                            for name, path in paths.items()}}
