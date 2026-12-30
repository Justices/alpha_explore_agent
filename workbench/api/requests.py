"""Decode Workbench planning and launch JSON into application arguments."""

from types import SimpleNamespace

from alpha_research.domain.requests import MAX_NATIVE_ITERATIONS, regular_datasets
from alpha_research.domain.research_goal import validate_goal
from alpha_research.domain.simulation_limits import simulation_slots


def _regular(data, planning):
    scope = {"region", "category", "universe", "delay", "dataset_ids"}
    launch = {"objective", "max_batches", "simulation_slots", "max_simulations", "ppa",
              "continuous", "optimize_selected", "goal_criteria"}
    if data.keys() - (scope if planning else scope | launch):
        raise ValueError("Regular 参数包含不支持的字段")
    delay = data.get("delay", 1)
    if type(delay) is not int or delay != 1:
        raise ValueError("Regular 研究仅支持 Delay 1")
    if "dataset_ids" in data:
        ids = data.pop("dataset_ids")
        if not isinstance(ids, list):
            raise ValueError("Dataset ID 必须是非空且不重复的列表")
        data["dataset"] = list(regular_datasets(ids))
    if planning:
        data["delay"] = delay
        return "plan-regular"

    for key in ("max_batches", "max_simulations"):
        if key in data and (type(data[key]) is not int or data[key] < 1):
            raise ValueError("批次和表达式回测预算必须是正整数")
    if "simulation_slots" in data:
        simulation_slots(data["simulation_slots"])
    for key in ("ppa", "continuous", "optimize_selected"):
        if key in data and type(data[key]) is not bool:
            raise ValueError(f"{key} 必须是布尔值")
    if data.get("optimize_selected") and data.get("continuous"):
        raise ValueError("复盘优化需要有限轮次及明确授权")
    for key in launch - {"objective", "goal_criteria"}:
        data.setdefault(key, None)
    return "run-campaign"


def _native(data, workflow, planning):
    allowed = {"region", "objective", "delay" if workflow == "super" else "alpha_id"}
    if not planning:
        allowed.update(("max_iterations", "goal_criteria"))
    if data.keys() - allowed:
        raise ValueError("研究参数包含不支持的字段")
    delay = data.get("delay")
    if delay is not None and (type(delay) is not int or delay < 0):
        raise ValueError("Super Delay 必须是非负整数")
    iterations = data.get("max_iterations", 1)
    if type(iterations) is not int or not 1 <= iterations <= MAX_NATIVE_ITERATIONS:
        raise ValueError(f"迭代预算必须是 1 到 {MAX_NATIVE_ITERATIONS} 的整数")
    return ("plan-" if planning else "run-") + workflow


def launch_request(data, *, planning):
    """Validate before opening a workspace. Preserve omitted launch options for replay."""
    if not isinstance(data, dict):
        raise ValueError("研究请求必须是 JSON 对象")
    fields = dict(data)
    workflow = fields.pop("workflow", "regular")
    if workflow == "regular":
        command = _regular(fields, planning)
        required = ("region",) if planning else ("region", "objective")
    elif workflow in ("super", "optimization"):
        command = _native(fields, workflow, planning)
        required = ("region", "objective") if workflow == "super" else (
            ("alpha_id",) if planning else ("alpha_id", "objective"))
    else:
        raise ValueError("不支持的研究工作流")

    for key in ("region", "objective", "alpha_id", "category", "universe"):
        if key not in required and key not in fields:
            continue
        value = fields.get(key)
        if value is None and key not in required and workflow == "optimization":
            continue
        if not isinstance(value, str) or not value.strip() or "\x00" in value:
            raise ValueError(f"{key} 必须是非空文本")
        fields[key] = value.strip()
    if "goal_criteria" in fields:
        fields["goal_criteria"] = validate_goal(fields["goal_criteria"], optimize_selected=fields.get("optimize_selected"))
    defaults = dict(region=None, delay=None, objective=None, category=None, universe=None, dataset=None)
    return workflow, SimpleNamespace(command=command, **(defaults | fields))
