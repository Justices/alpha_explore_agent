"""Portable command and environment for admitted research processes."""

import os
import sys

from alpha_research.state.launch_lifecycle import LAUNCH_ID_ENV, LAUNCH_ROOT_ENV
from alpha_research.observability import WIRE_ENV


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
        if key not in (LAUNCH_ID_ENV, LAUNCH_ROOT_ENV, WIRE_ENV)
    }
    env.update(PYTHONIOENCODING="utf-8:strict", PYTHONUTF8="1", PYTHONUNBUFFERED="1")
    return env
