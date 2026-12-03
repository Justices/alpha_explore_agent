"""Validate an explicit native simulation recovery target."""

from pathlib import Path


def recovery_intent_path(root, target):
    """Resolve only an existing, non-symlink Simulation Intent under state-root."""
    if not isinstance(target, str) or not target.strip():
        raise ValueError("Simulation Intent 路径无效")
    root = Path(root).resolve()
    path = Path(target).expanduser()
    if not path.is_absolute() or not path.name.endswith("_simulation_intent.json"):
        raise ValueError("仅允许核对状态目录内的 Simulation Intent 文件")
    try:
        relative = path.relative_to(root)
    except ValueError as exc:
        raise ValueError("Simulation Intent 位于当前 state-root 之外") from exc
    if not relative.parts or any(part in {"", ".", ".."} for part in relative.parts):
        raise ValueError("Simulation Intent 路径包含非法目录段")
    current = root
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            raise ValueError("Simulation Intent 路径不能经过符号链接")
    if not current.is_file():
        raise ValueError("Simulation Intent 文件不存在或不可读取")
    resolved = current.resolve(strict=True)
    if not resolved.is_relative_to(root):
        raise ValueError("Simulation Intent 位于当前 state-root 之外")
    return resolved
