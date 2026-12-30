"""Decode HTTP values to the same business arguments accepted by the CLI."""

import json
from types import SimpleNamespace

from alpha_research.domain.research_goal import validate_goal

from alpha_research.domain.simulation_limits import simulation_slots


def _goal_arguments(data):
    if "goal_criteria" not in data:
        return []
    goal = validate_goal(data["goal_criteria"], optimize_selected=data.get("optimize_selected", False))
    return ["--goal-criteria=" + json.dumps(goal, separators=(",", ":"))]


def campaign_arguments(data, *, typed=False):
    required = ("region", "objective")
    optional_text = ("category", "universe")
    if (
        not isinstance(data, dict)
        or not all(key in data for key in required)
        or set(data)
        - {
            *required,
            *optional_text,
            "dataset_ids",
            "delay",
            "ppa",
            "max_batches",
            "simulation_slots",
            "max_simulations",
            "continuous",
            "optimize_selected", "goal_criteria",
        }
    ):
        raise ValueError("需要 Region 和研究目标")
    for key in ("region", "objective", *optional_text):
        if key in data and (
            not isinstance(data[key], str)
            or not data[key].strip()
            or "\x00" in data[key]
        ):
            raise ValueError(f"{key} 必须是非空文本")
    if "max_batches" in data and (
        type(data["max_batches"]) is not int or data["max_batches"] < 1
    ):
        raise ValueError("批次预算必须是正整数")
    if "simulation_slots" in data:
        simulation_slots(data["simulation_slots"])
    if "max_simulations" in data and (
        type(data["max_simulations"]) is not int or data["max_simulations"] < 1
    ):
        raise ValueError("表达式回测总额必须是正整数")
    if "delay" in data and (type(data["delay"]) is not int or data["delay"] != 1):
        raise ValueError("Regular 研究仅支持 Delay 1")
    datasets = data.get("dataset_ids", [])
    if not isinstance(datasets, list) or ("dataset_ids" in data and not datasets) or any(
        not isinstance(value, str) or not value.strip() or "\x00" in value
        for value in datasets
    ):
        raise ValueError("Dataset ID 必须是互不重复的非空文本")
    datasets = [value.strip() for value in datasets]
    if len(set(datasets)) != len(datasets):
        raise ValueError("Dataset ID 必须是互不重复的非空文本")
    ppa = data.get("ppa", False)
    if type(data.get("continuous", False)) is not bool:
        raise ValueError("持续研究必须是布尔值")
    if type(ppa) is not bool:
        raise ValueError("PPA Profile 必须显式启用")
    if type(data.get("optimize_selected", False)) is not bool or (data.get("optimize_selected") and data.get("continuous")):
        raise ValueError("复盘优化需要有限轮次及明确授权")
    goal = _goal_arguments(data)
    if typed:
        return _arguments("run-campaign", data, datasets)
    args = ["run-campaign"]
    for key in (
        *required,
        "max_batches",
        "category",
        "delay",
        "universe",
        "simulation_slots",
        "max_simulations",
    ):
        if key in data:
            value = (
                data[key].strip() if key in (*required, *optional_text) else data[key]
            )
            args.append(f"--{key.replace('_', '-')}={value}")
    args.extend(f"--dataset={dataset}" for dataset in datasets)
    if "ppa" in data:
        args.append("--ppa" if ppa else "--no-ppa")
    if data.get("optimize_selected"):
        args.append("--optimize-selected")
    if data.get("continuous"):
        args.append("--continuous")
    return args + goal


def research_arguments(data, *, typed=False):
    """Build a validated CLI command for one of the three research workflows."""
    if not isinstance(data, dict):
        raise ValueError("研究启动请求必须是 JSON 对象")
    workflow = data.get("workflow", "regular")
    if workflow == "regular":
        return (
            workflow,
            campaign_arguments(
                {key: value for key, value in data.items() if key != "workflow"}, typed=typed
            ),
            None,
        )

    if workflow == "super":
        allowed = {"workflow", "region", "objective", "delay", "max_iterations", "goal_criteria"}
        if set(data) - allowed:
            raise ValueError("Super 启动参数包含不支持的字段")
        for key in ("region", "objective"):
            value = data.get(key)
            if not isinstance(value, str) or not value.strip() or "\x00" in value:
                raise ValueError(f"{key} 必须是非空文本")
        delay = data.get("delay")
        if delay is not None and (type(delay) is not int or delay < 0):
            raise ValueError("Super Delay 必须是非负整数")
        iterations = data.get("max_iterations", 1)
        if type(iterations) is not int or not 1 <= iterations <= 20:
            raise ValueError("Super 迭代预算必须是 1 到 20 的整数")
        goal = _goal_arguments(data)
        if typed:
            return workflow, _arguments("run-super", data), None
        args = [
            "run-super",
            f"--region={data['region'].strip()}",
            f"--objective={data['objective'].strip()}",
            f"--max-iterations={iterations}",
        ]
        if delay is not None:
            args.append(f"--delay={delay}")
        return workflow, args + goal, None

    if workflow == "optimization":
        allowed = {"workflow", "alpha_id", "objective", "region", "max_iterations", "goal_criteria"}
        if set(data) - allowed:
            raise ValueError("Alpha 优化启动参数包含不支持的字段")
        for key in ("alpha_id", "objective"):
            value = data.get(key)
            if not isinstance(value, str) or not value.strip() or "\x00" in value:
                raise ValueError(f"{key} 必须是非空文本")
        region = data.get("region")
        if region is not None and (
            not isinstance(region, str) or not region.strip() or "\x00" in region
        ):
            raise ValueError("Region 必须是非空文本")
        iterations = data.get("max_iterations", 1)
        if type(iterations) is not int or not 1 <= iterations <= 20:
            raise ValueError("Alpha 优化迭代预算必须是 1 到 20 的整数")
        goal = _goal_arguments(data)
        if typed:
            return workflow, _arguments("run-optimization", data), None
        args = [
            "run-optimization",
            f"--alpha-id={data['alpha_id'].strip()}",
            f"--objective={data['objective'].strip()}",
            f"--max-iterations={iterations}",
        ]
        if region:
            args.append(f"--region={region.strip()}")
        return workflow, args + goal, data["alpha_id"].strip()

    raise ValueError("不支持的研究工作流")


def plan_arguments(data, *, typed=False):
    """Build a read-only BRAIN planning command without requiring model roles."""
    if not isinstance(data, dict):
        raise ValueError("预检请求必须是 JSON 对象")
    workflow = data.get("workflow", "regular")
    if workflow == "regular":
        allowed = {"workflow", "region", "dataset_ids", "category", "delay", "universe"}
        if set(data) - allowed:
            raise ValueError("Regular 预检参数包含不支持的字段")
        region = data.get("region")
        if not isinstance(region, str) or not region.strip() or "\x00" in region:
            raise ValueError("Region 必须是非空文本")
        delay = data.get("delay", 1)
        if type(delay) is not int or delay != 1:
            raise ValueError("Regular 预检必须使用 Delay 1")
        dataset_ids = data.get("dataset_ids")
        if "dataset_ids" in data:
            if (
                not isinstance(dataset_ids, list)
                or not dataset_ids
                or any(
                    not isinstance(item, str) or not item.strip() or "\x00" in item
                    for item in dataset_ids
                )
            ):
                raise ValueError("Dataset ID 必须是非空且不重复的列表")
            dataset_ids = [item.strip() for item in dataset_ids]
            if len(set(dataset_ids)) != len(dataset_ids):
                raise ValueError("Dataset ID 必须是非空且不重复的列表")
        if typed:
            return workflow, _arguments("plan-regular", dict(data, delay=delay), dataset_ids), None
        args = ["plan-regular", f"--region={region.strip()}", "--delay=1"]
        if dataset_ids:
            for dataset_id in dataset_ids:
                args.append(f"--dataset={dataset_id}")
        for key in ("category", "universe"):
            value = data.get(key)
            if value is not None:
                if not isinstance(value, str) or not value.strip() or "\x00" in value:
                    raise ValueError(f"{key} 必须是非空文本")
                args.append(f"--{key}={value.strip()}")
        return workflow, args, None

    if workflow == "super":
        allowed = {"workflow", "region", "objective", "delay"}
        if set(data) - allowed:
            raise ValueError("Super 预检参数包含不支持的字段")
        for key in ("region", "objective"):
            value = data.get(key)
            if not isinstance(value, str) or not value.strip() or "\x00" in value:
                raise ValueError(f"{key} 必须是非空文本")
        if typed:
            return workflow, _arguments("plan-super", data), None
        args = [
            "plan-super",
            f"--region={data['region'].strip()}",
            f"--objective={data['objective'].strip()}",
        ]
        delay = data.get("delay")
        if delay is not None:
            if type(delay) is not int or delay < 0:
                raise ValueError("Super Delay 必须是非负整数")
            args.append(f"--delay={delay}")
        return workflow, args, None

    if workflow == "optimization":
        allowed = {"workflow", "alpha_id", "objective", "region"}
        if set(data) - allowed:
            raise ValueError("Alpha 来源预检参数包含不支持的字段")
        alpha_id = data.get("alpha_id")
        if not isinstance(alpha_id, str) or not alpha_id.strip() or "\x00" in alpha_id:
            raise ValueError("Alpha ID 必须是非空文本")
        if typed:
            return workflow, _arguments("plan-optimization", data), None
        args = ["plan-optimization", f"--alpha-id={alpha_id.strip()}"]
        objective = data.get("objective")
        if objective is not None:
            if (
                not isinstance(objective, str)
                or not objective.strip()
                or "\x00" in objective
            ):
                raise ValueError("优化目标必须是非空文本")
            args.append(f"--objective={objective.strip()}")
        region = data.get("region")
        if region is not None:
            if not isinstance(region, str) or not region.strip() or "\x00" in region:
                raise ValueError("Region 必须是非空文本")
            args.append(f"--region={region.strip()}")
        return workflow, args, alpha_id.strip()

    raise ValueError("不支持的预检工作流")


def _arguments(command, data, datasets=None):
    fields = {k: (v.strip() if isinstance(v, str) else v) for k, v in data.items() if k not in ("dataset_ids", "workflow")}
    defaults = dict(region=None, delay=None, objective=None, category=None, universe=None, dataset=datasets if "dataset_ids" in data else None)
    if command == "run-campaign":
        defaults.update(max_batches=None, max_simulations=None, continuous=None, optimize_selected=None,
                        ppa=None, simulation_slots=None)
    return SimpleNamespace(command=command, **(defaults | fields))


def launch_request(data, *, planning):
    workflow, args, _ = (plan_arguments if planning else research_arguments)(data, typed=True)
    return workflow, args
