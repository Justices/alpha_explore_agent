"""Pin approved configuration and model roles for a research task.

A browser selects registry IDs, never transport definitions, provider payloads,
or credentials. No function here invokes a model or BRAIN endpoint.
"""

from pathlib import Path
import hashlib
import json

from alpha_research.state.store import atomic_write_json

from alpha_research.config import config_path, is_default_config_path, load_config
from alpha_research.state.paths import expand_path

from alpha_research.agents.readiness import inspect_live_model_roles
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


def registry_path(agent_args, root):
    configured = _argument(agent_args, "--registry")
    if configured:
        return expand_path(configured).absolute()
    override = Path(root) / "config" / "model_registry.json"
    return override if override.exists() else bundled_registry_path()


def research_config_path(agent_args, root):
    configured = _argument(agent_args, "--config")
    return expand_path(configured).absolute() if configured else config_path(root)


def initialize_research_config(agent_args, root):
    """Use the CLI's canonical config contract, including default initialization.

    Never create a missing custom config or overwrite invalid Scope data.
    """
    path = research_config_path(agent_args, root)
    try:
        return load_config(path, initialize=is_default_config_path(path, root))
    except FileNotFoundError as exc:
        raise ValueError("指定的研究配置文件不存在，请检查 --config 路径") from exc
    except (OSError, ValueError, RuntimeError) as exc:
        raise ValueError(
            "研究配置无法初始化或读取，请检查配置内容、路径及目录权限"
        ) from exc


def listed_models(agent_args, root):
    """Return no-secret metadata for the UI selection controls."""
    return describe_registry(load_registry(registry_path(agent_args, root)))


def checked_selection(payload, agent_args, root):
    """Return immutable role IDs and the effective profile fingerprint.

    This preflight checks local prerequisites only. A healthy executable or
    present API key does not assert remote login or provider readiness.
    """
    if (
        not isinstance(payload, dict)
        or set(payload) != {"lead", "executor"}
        or any(
            not isinstance(payload.get(role), str) or not payload[role].strip()
            for role in ("lead", "executor")
        )
    ):
        raise ValueError("研究启动必须明确选择 Lead 与 Executor 模型")
    config = initialize_research_config(agent_args, root)
    # Validate the accounting contract and fixed model routing before launch.
    # Accumulated calls and tokens are statistics, not execution quotas.
    validate_policy(config.get("model_governance"))
    ready = inspect_live_model_roles(
        config,
        registry_path(agent_args, root),
        lead=payload["lead"],
        executor=payload["executor"],
    )
    if ready["status"] != "READY_LOCAL":
        missing = ", ".join(
            role for role, detail in ready["roles"].items() if not detail["ready_local"]
        )
        raise ValueError(
            "模型本地条件不满足（"
            + missing
            + "）；检查 CLI、SDK 或 API Key 环境变量后重试"
        )
    return {
        "lead": payload["lead"],
        "executor": payload["executor"],
        "profile_sha256": ready["profile_sha256"],
    }


class TaskConfiguration:
    def __init__(self, *, root, arguments):
        self.root = Path(root).resolve()
        self.arguments = tuple(arguments)

    def snapshot(self, selection):
        config = initialize_research_config(self.arguments, self.root)
        source = registry_path(self.arguments, self.root)
        if source.is_symlink():
            raise ValueError("model registry symlink forbidden")
        registry = load_registry(source)
        if selection:
            pinned = checked_selection(
                {key: selection[key] for key in ("lead", "executor")},
                self.arguments,
                self.root,
            )
            if pinned != selection:
                raise ValueError("model selection changed while creating the task")
        return {
            "config": {key: value for key, value in config.items() if key != "model"},
            "registry": registry,
        }

    @staticmethod
    def digest(value):
        return hashlib.sha256(
            json.dumps(
                value,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            ).encode("utf-8")
        ).hexdigest()

    def pin(self, directory, snapshot):
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        hashes = {}
        for key, name in (
            ("config", "nastu_quant.json"),
            ("registry", "model_registry.json"),
        ):
            path = directory / name
            value = snapshot[key]
            if path.is_symlink() or path.parent.is_symlink():
                raise ValueError("task configuration symlink forbidden")
            if path.exists():
                if self.digest(
                    json.loads(path.read_text(encoding="utf-8"))
                ) != self.digest(value):
                    raise ValueError(
                        "partial task configuration differs from the operation receipt"
                    )
            else:
                atomic_write_json(path, value)
            hashes[key + "_sha256"] = self.digest(value)
        return hashes

    def verify(self, directory, row):
        for key, name in (
            ("config_sha256", "nastu_quant.json"),
            ("registry_sha256", "model_registry.json"),
        ):
            path = Path(directory) / name
            if (
                path.is_symlink()
                or self.digest(json.loads(path.read_text(encoding="utf-8"))) != row[key]
            ):
                raise ValueError("task configuration changed after admission")
