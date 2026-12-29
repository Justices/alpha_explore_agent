"""Explicit provider registration and role runtime composition."""

import os
from copy import deepcopy
from alpha_research.state.deployment_environment import without_database_settings
from alpha_research.agents.backend_validation import PROVIDERS
from alpha_research.agents.router import RoleRouter
from alpha_research.integrations.model.errors import ModelError
from alpha_research.integrations.model.providers.cli import (
    CliModelProvider,
    LocalCliModelTool,
)
from alpha_research.integrations.model.providers.openai import OpenAIModelProvider
from alpha_research.integrations.model.providers.antigravity import (
    AntigravityModelProvider,
)
from alpha_research.integrations.model.providers.mock import MockModelProvider


class ModelProviderRegistry:
    def __init__(self, *, environ=None, sdk_factory=None):
        self.environ = without_database_settings(os.environ if environ is None else environ)
        self.sdk_factory = sdk_factory

    def build(self, config):
        if not isinstance(config, dict):
            raise ModelError("model configuration must be an object")
        config = deepcopy(config)
        provider = config.get("provider")
        if not isinstance(provider, str) or not provider:
            raise ModelError("model provider must be a nonempty string")
        if provider not in PROVIDERS:
            raise ModelError(f"unsupported model provider: {provider}")
        transport = PROVIDERS[provider].transport
        if transport == "cli":
            return CliModelProvider(
                config, tool=LocalCliModelTool(config, dict(self.environ))
            )
        if transport == "openai":
            return OpenAIModelProvider(
                config, sdk_factory=self.sdk_factory, environ=self.environ
            )
        if transport == "antigravity":
            return AntigravityModelProvider(config, environ=self.environ)
        if transport == "fixture":
            return MockModelProvider(config)
        raise ModelError(f"unsupported model provider: {provider}")


def build_model_provider(config, *, sdk_factory=None, environ=None):
    return ModelProviderRegistry(environ=environ, sdk_factory=sdk_factory).build(config)


def build_model_runtime(config):
    if not isinstance(config, dict):
        raise ModelError("model configuration must be an object")
    if config.get("provider") != "role_router":
        raise ModelError(
            "model runtime requires provider=role_router and registered roles"
        )
    return RoleRouter(config, backend_factory=ModelProviderRegistry().build)
