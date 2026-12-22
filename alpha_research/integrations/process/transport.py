"""Portable command and environment for admitted research processes."""

import os
import sys

from alpha_research.state.deployment_environment import without_database_settings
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
        for key, value in without_database_settings(os.environ).items()
        if key not in ("ALPHA_WORKBENCH_LAUNCH_ID", "ALPHA_WORKBENCH_STATE_ROOT", WIRE_ENV)
    }
    env.update(PYTHONIOENCODING="utf-8:strict", PYTHONUTF8="1", PYTHONUNBUFFERED="1")
    return env
