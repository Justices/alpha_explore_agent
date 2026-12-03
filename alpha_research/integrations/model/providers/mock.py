"""Explicit deterministic provider for offline fixtures."""
import copy
from alpha_research.agents.model_contracts import ProviderResponse
from alpha_research.agents.configuration import AgentConfigError


class MockModelProvider:
    """Deterministic offline provider; no network, subprocesses or external actions."""
    is_offline_mock = True

    def __init__(self, config):
        self.config = copy.deepcopy(config)

    def complete(self, invocation):
        task, context = invocation.task, invocation.context
        responses = self.config.get("responses", {})
        if task not in responses:
            raise AgentConfigError(f"missing offline mock response for {task}")
        answer = responses[task]
        if isinstance(answer, list):
            index = context.get("round_index", 0) if isinstance(context, dict) else 0
            if type(index) is not int or not 0 <= index < len(answer):
                raise AgentConfigError(f"mock response exhausted for {task}")
            answer = answer[index]
        if not isinstance(answer, dict):
            raise AgentConfigError("offline mock response must be a JSON object")
        return ProviderResponse.create(answer, model="offline-mock")


