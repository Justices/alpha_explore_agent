"""Pin approved configuration and model roles for a research task.

A browser selects registry IDs, never transport definitions, provider payloads,
or credentials. No function here invokes a model or BRAIN endpoint.
"""


from alpha_research.state.fingerprint import fingerprint_json

from alpha_research.config import default_config, load_config
from alpha_research.state.paths import expand_path

from alpha_research.agents.readiness import inspect_model_profile, registered_model_profile
from alpha_research.agents.governance import validate_policy
from alpha_research.agents.registry import (
    bundled_registry_path,
    describe_registry,
    load_registry,
)


def _argument(agent_args, name):
    for index, item in enumerate(agent_args):
        if item == name:
            if index + 1 >= len(agent_args):
                raise ValueError(f"missing {name} value")
            return agent_args[index + 1]
        if item.startswith(name + "="):
            return item[len(name) + 1 :]
    return None


def registry_path(agent_args):
    configured = _argument(agent_args, "--registry")
    if configured:
        return expand_path(configured).absolute()
    return bundled_registry_path()


def initialize_research_config(agent_args):
    """Only explicitly selected configuration may override deployment defaults."""
    configured = _argument(agent_args, "--config")
    if configured is None:
        return default_config()
    try:
        return load_config(expand_path(configured).absolute(), initialize=False)
    except FileNotFoundError as exc:
        raise ValueError("指定的研究配置文件不存在，请检查 --config 路径") from exc
    except (OSError, ValueError, RuntimeError) as exc:
        raise ValueError(
            "研究配置无法初始化或读取，请检查配置内容、路径及目录权限"
        ) from exc


def listed_models(agent_args):
    """Return no-secret metadata for the UI selection controls."""
    return describe_registry(load_registry(registry_path(agent_args)))


def checked_selection(payload, agent_args):
    """Return immutable role IDs and the effective profile fingerprint.

    This preflight checks local prerequisites only. A healthy executable or
    present API key does not assert remote login or provider readiness.
    """
    if not isinstance(payload, dict) or set(payload) != {"lead", "executor"}:
        raise ValueError("研究启动必须明确选择 Lead 与 Executor 模型")
    return TaskConfiguration(arguments=agent_args).snapshot(payload)["selection"]


def model_for_roles(snapshot, lead, executor):
    if "selection" in snapshot:
        selected = snapshot["selection"]
        if (lead, executor) != (selected["lead"], selected["executor"]):
            raise ValueError("model selection changed while creating the task")
        return snapshot["model"]
    return registered_model_profile(snapshot["registry"], lead, executor)


def _pin_selection(snapshot, selection):
    if not isinstance(selection, dict) or set(selection) not in (
        {"lead", "executor"}, {"lead", "executor", "profile_sha256"}
    ):
        raise ValueError("研究启动必须明确选择 Lead 与 Executor 模型")
    lead, executor = selection["lead"], selection["executor"]
    validate_policy(snapshot["config"].get("model_governance"))
    model = registered_model_profile(snapshot["registry"], lead, executor)
    ready = inspect_model_profile(model)
    if ready["status"] != "READY_LOCAL":
        missing = ", ".join(
            role for role, detail in ready["roles"].items() if not detail["ready_local"]
        )
        raise ValueError(
            "模型本地条件不满足（"
            + missing
            + "）；检查 CLI、SDK 或 API Key 环境变量后重试"
        )
    pinned = {"lead": lead, "executor": executor, "profile_sha256": ready["profile_sha256"]}
    if "profile_sha256" in selection and selection != pinned:
        raise ValueError("model selection changed while creating the task")
    return {**snapshot, "selection": pinned, "model": model}



class TaskConfiguration:
    def __init__(self, *, arguments):
        self.arguments = tuple(arguments)

    def snapshot(self, selection):
        config = initialize_research_config(self.arguments)
        source = registry_path(self.arguments)
        if source.is_symlink():
            raise ValueError("model registry symlink forbidden")
        snapshot = {
            "config": {key: value for key, value in config.items() if key != "model"},
            "registry": load_registry(source),
        }
        return snapshot if selection is None else _pin_selection(snapshot, selection)

    digest = staticmethod(fingerprint_json)
