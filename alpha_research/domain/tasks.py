"""Immutable execution bindings shared by process and in-process launchers."""



def task_display_name(value):
    """A local task label, never part of a research command or model input."""
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 80:
        raise ValueError("任务名称须为 1 至 80 个字符")
    if len(value.splitlines()) > 1 or any(ord(c) < 32 or 127 <= ord(c) <= 159 for c in value):
        raise ValueError("任务名称仅支持单行文字")
    return value.strip()
