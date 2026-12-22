import copy

from alpha_research.errors import ResearchControlError

from alpha_research.orchestration.contracts.workflow import command_and_args

from alpha_research.orchestration.contracts.workflow import validate_workflow_request

from alpha_research.state.fingerprint import fingerprint_json

SCHEMA_VERSION = 1

def _validated_task(task):
    if not isinstance(task, dict):
        raise ResearchControlError("execution plan requires a saved task record")
    task_id = task.get("task_id")
    if (not isinstance(task_id, str) or len(task_id) != 32
            or any(c not in "0123456789abcdef" for c in task_id)):
        raise ResearchControlError("invalid task ID")
    if task.get("schema_version") != 1:
        raise ResearchControlError("unsupported task schema")
    if task.get("status") != "CREATED":
        raise ResearchControlError("only an unstarted task can be planned")
    request = task.get("request")
    workflow = task.get("workflow")
    validate_workflow_request(workflow, request)
    if fingerprint_json(request) != task.get("request_sha256"):
        raise ResearchControlError("saved request does not match fingerprint")
    command, _ = command_and_args(workflow, request)
    budget = task.get("budget")
    if (not isinstance(budget, dict) or type(budget.get("limit")) is not int
            or budget["limit"] != 1 or budget.get("reserved") != 0
            or budget.get("used") != 0):
        raise ResearchControlError("planning requires unspent one-batch budget")
    if task.get("recovery_target") is not None:
        raise ResearchControlError("planning refuses tasks with recovery state")
    return command

def build_execution_proposal(task):
    """Create inspect-only evidence, never an execution authorization."""
    command = _validated_task(task)
    return {
        "schema_version": SCHEMA_VERSION,
        "status": "PROPOSED_NOT_AUTHORIZED",
        "task_id": task["task_id"],
        "workflow": task["workflow"],
        "command": command,
        "request_sha256": task["request_sha256"],
        "request": copy.deepcopy(task["request"]),
        "limits": {"orchestrator_execute_attempts": 1},
        "authorization": None,
        "allow_model_call": False,
        "allow_brain_simulation": False,
        "allow_alpha_submission": False,
    }
