"""Read-only projection of independent cognition evidence and results."""
from alpha_research.application.cognition_evidence import evidence_path, verify_frozen
from alpha_research.state.sealed import is_sealed_state
from alpha_research.state.store import read_json
from alpha_research.state.fingerprint import fingerprint_json


def cognition_status(task_record, workspace):
    task_id = task_record["task_id"]
    path = evidence_path(workspace)
    result_path = path.with_name("result.json")
    report = {"task": task_record, "catalog_status": "NOT_FOUND", "result_status": "NOT_FOUND"}
    if path.exists():
        partition = verify_frozen(read_json(path), task_record)
        report.update(catalog_status="FROZEN", catalog_evidence=partition["evidence"])
    if result_path.is_symlink():
        raise ValueError("untrusted cognition result")
    if result_path.exists():
        result = read_json(result_path)
        if (not is_sealed_state(result) or result.get("schema_version") != 1
                or result.get("task_id") != task_id
                or result.get("command_sha256") != fingerprint_json(task_record["args"])):
            raise ValueError("invalid cognition result")
        report.update(result_status="AVAILABLE", result=result["result"])
    return report
