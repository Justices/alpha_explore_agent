"""Read-only projection of independent cognition evidence and results."""
from alpha_research.application.cognition_evidence import evidence_path, verify_frozen
from alpha_research.application.profile_build_state import ProfileBuildState
from alpha_research.domain.cognition_tasks import CognitionTask
from alpha_research.state.filesystem import LocalFileSystem as FS
from alpha_research.state.sealed import is_sealed_state
from alpha_research.state.store import read_json
from alpha_research.state.fingerprint import fingerprint_json


def cognition_status(task_record, workspace):
    task_id = task_record["task_id"]
    path = evidence_path(workspace)
    result_path = path.with_name("result.json")
    report = {"task": task_record, "catalog_status": "NOT_FOUND", "result_status": "NOT_FOUND"}
    state = ProfileBuildState(workspace)
    if FS.path(state.path).exists():
        task = CognitionTask.parse(task_record["args"])
        plan = state.frozen(task_record, task)["plan"]
        progress = state.summary(plan)
        report.update(catalog_status="FROZEN", profile_plan={
            "plan_id": plan["plan_id"], "plan_sha256": plan["state_sha256"],
            "catalog_sha256": plan["sources"]["scope"]["sha256"], "scope": task.scope,
            "targets_total": plan["targets_total"], "dataset_count": plan["dataset_count"],
            "mode": plan["request"]["mode"], "stages": plan["request"]["stages"],
            "action": plan["items"][0]["action"] if len(plan["items"]) == 1 else "MULTIPLE",
            "missing_partitions": plan["missing_partitions"], "effective_budget": plan["model"]["budget"],
            "sample_count": sum(len(i["sample_ids"]) for i in plan["items"] if i["stage"].endswith("_taxonomy")),
            **progress})
    elif path.exists():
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
        if "plan_sha256" in result["result"] and "profile_plan" not in report:
            raise ValueError("missing frozen profile plan")
        if "profile_plan" in report and (
                result["result"].get("plan_sha256") != report["profile_plan"]["plan_sha256"]
                or result["result"].get("progress_sha256") != report["profile_plan"]["progress_sha256"]):
            raise ValueError("profile task result differs from frozen progress")
        report.update(result_status="AVAILABLE", result=result["result"])
    return report
