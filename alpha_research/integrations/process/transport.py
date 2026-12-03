"""UTF-8 JSON boundary for workbench-owned Python child processes."""

import json
import os
import subprocess
import sys

from alpha_research.state.launch_lifecycle import LAUNCH_ID_ENV, LAUNCH_ROOT_ENV


class StatusReadError(RuntimeError):
    """Status is temporarily unavailable; never include raw child output."""


def agent_command(agent_args, command):
    return [
        sys.executable,
        "-X",
        "utf8",
        "-B",
        "-m",
        "alpha_research",
        *agent_args,
        *command,
    ]


def agent_env():
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in (LAUNCH_ID_ENV, LAUNCH_ROOT_ENV)
    }
    env.update(PYTHONIOENCODING="utf-8:strict", PYTHONUTF8="1")
    return env


def read_agent_status(agent_args, *, cwd, timeout=20):
    """Capture bytes, then strictly decode/parse on the requesting thread.

    Windows subprocess.communicate uses background pipe reader threads.
    Text-mode decoding failures there can silently leave stdout as None.
    Keep the pipe transport binary and validate the entire JSON object.
    """
    try:
        result = subprocess.run(
            agent_command(agent_args, ["status"]),
            cwd=cwd,
            env=agent_env(),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=timeout,
            check=True,
        )
    except subprocess.TimeoutExpired:
        raise StatusReadError("状态查询超时") from None
    except (OSError, subprocess.SubprocessError, ValueError):
        raise StatusReadError("状态查询子进程执行失败") from None
    if not isinstance(result.stdout, bytes) or not result.stdout.strip():
        raise StatusReadError("状态查询未返回有效数据")
    try:
        payload = json.loads(result.stdout.decode("utf-8", errors="strict"))
    except (UnicodeError, ValueError):
        raise StatusReadError("状态查询返回了无效 UTF-8 JSON") from None
    if not isinstance(payload, dict):
        raise StatusReadError("状态查询结果不是 JSON 对象")
    return payload
