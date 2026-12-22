from alpha_research.domain.research_contract import current_research_contract

from alpha_research.domain.cognition_tasks import COGNITION_WORKFLOWS

def _attach_campaign_owner(row, task):
    compatible = current_research_contract(task) and row.get("contract_compatible", True)
    models = task.get("models")
    result = {
        **row,
        "task_id": task["task_id"],
        "contract_compatible": compatible,
        "models": {key: models.get(key) for key in ("lead", "executor")}
        if isinstance(models, dict) else {},
    }
    if not compatible:
        result.update(resumable=False, can_enable_continuation=False)
    return result

def _ambiguous_campaign_owner(row):
    result = {
        **row,
        "status": "ownership_ambiguous",
        "resumable": False,
        "can_enable_continuation": False,
    }
    result.pop("task_id", None)
    return result

def _task_scope(row):
    """Display only explicitly recorded CLI scope; never infer platform defaults."""
    names = {"region", "delay", "universe", "dataset", "category", "alpha-id", "objective", "max-batches",
             "profile-plan"}
    args = row.get("args") or []
    scope = {}
    datasets = []
    for index, arg in enumerate(args):
        if not isinstance(arg, str) or not arg.startswith("--"):
            continue
        name, sep, value = arg[2:].partition("=")
        if name not in names:
            continue
        if not sep:
            value = args[index + 1] if index + 1 < len(args) else None
        if isinstance(value, str) and value and not value.startswith("--"):
            if name == "dataset":
                datasets.append(value)
            scope[name.replace("-", "_")] = value
    if len(datasets) > 1:
        scope.update(dataset=datasets[0], dataset_ids=datasets)
    return scope

def _task_kind(row):
    workflow = row.get("workflow", "")
    args = row.get("args") or []
    if workflow.endswith("_plan"):
        return "plan"
    if workflow in COGNITION_WORKFLOWS:
        return "cognition"
    if args and args[0] == "prestudy-fields":
        return "prestudy"
    return "alpha" if workflow in {"regular", "super", "optimization"} else "other"
