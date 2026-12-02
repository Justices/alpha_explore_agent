"""Replaceable JSON decision service for the research agent.

The agent depends only on ``complete_json(task, context)``.
"""

from alpha_research.integrations.model.errors import ModelError


def build_model_client(config):
    if not isinstance(config, dict):
        raise ModelError("model configuration must be an object")
    if config.get("provider") != "role_router":
        raise ModelError("model runtime requires provider=role_router and registered roles")
    from alpha_research.agents.router import RoleRoutedModelClient
    return RoleRoutedModelClient(config)

