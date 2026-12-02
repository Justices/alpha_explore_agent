"""Replaceable JSON decision service for the research agent.

The agent depends only on ``complete_json(task, context)``.
"""
import os

from alpha_research.integrations.model.providers.cli import CLI_COMMANDS
from alpha_research.integrations.model.providers.cli import complete_cli
from alpha_research.integrations.model.providers.openai import complete_openai_sdk
from alpha_research.integrations.model.errors import ModelError
from alpha_research.integrations.model.metadata import InvocationMetadata


class ConfiguredModelClient(InvocationMetadata):
    """Route one model decision to its transport-specific adapter."""

    def __init__(self, config: dict, *, sdk_factory=None, environ=None):
        self.config = config
        self.sdk_factory = sdk_factory
        self.environ = os.environ if environ is None else environ
        self._init_invocation_metadata()

    def complete_json(self, task: str, context: dict, *, thread_path=None) -> dict:
        self._reset_invocation_metadata()
        provider = self.config.get("provider")
        if not isinstance(provider, str):
            raise ModelError("model provider must be a nonempty string")
        if provider in CLI_COMMANDS:
            return complete_cli(self, task, context, thread_path=thread_path)
        if provider == "openai_sdk":
            if thread_path is not None:
                raise ModelError("OpenAI SDK model API cannot use a CLI research thread")
            return complete_openai_sdk(self, task, context)
        raise ModelError(f"unsupported model provider: {provider}")

