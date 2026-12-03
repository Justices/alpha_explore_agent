"""Read-only, API-key-authenticated Google Antigravity SDK model adapter.

The SDK is optional (pip install google-antigravity). This adapter does NOT
expose tools, MCP servers, filesystem mutation or BRAIN operations.
The research gateway separately owns all non-idempotent simulation intents.
"""
from copy import deepcopy
import asyncio
import json
import os

from alpha_research.integrations.model.prompts import instruction_for
from alpha_research.agents.model_contracts import ProviderReceipt, ProviderResponse
from alpha_research.integrations.model.errors import ModelError
from alpha_research.integrations.model.json import decode_decision


class AntigravityAdapterError(ModelError):
    pass


def decode_json_object(message: str) -> dict:
    """Apply the canonical JSON decision codec to AGY's text response."""
    if not isinstance(message, str):
        raise AntigravityAdapterError("AGY returned a non-text response")
    try:
        result = decode_decision(message)
    except (TypeError, ValueError) as exc:
        raise AntigravityAdapterError("AGY response is invalid JSON") from exc
    if not isinstance(result, dict):
        raise AntigravityAdapterError("AGY response must be a JSON object")
    return result

class AntigravityModelProvider:
    def __init__(self, config, environ=None, agent_factory=None):
        self.config = deepcopy(config)
        self.environ = dict(os.environ if environ is None else environ)
        self.agent_factory = agent_factory

    def build_local_config(self, secret):
        """Construct read-only SDK configuration without starting an Agent."""
        try:
            from google.antigravity import LocalAgentConfig, types
            from google.antigravity.hooks import policy
        except ImportError as exc:
            raise AntigravityAdapterError(
                "install optional dependency google-antigravity for AGY SDK") from exc
        # Instructions are not a security boundary; constrain both tool
        # availability and runtime authorization. No BRAIN gateway is exposed.
        kwargs = {
            "system_instructions": (
                "You analyze supplied Alpha research evidence. Return one JSON "
                "object. Never infer that a simulation ran or a candidate qualified."
            ),
            "env": {"GEMINI_API_KEY": secret},
            "tools": [],
            "mcp_servers": [],
            "skills_paths": [],
            "capabilities": types.CapabilitiesConfig(
                enabled_tools=[types.BuiltinTools.FINISH],
                enable_subagents=False,
            ),
            "policies": [policy.deny("*"), policy.allow("finish")],
        }
        if self.config.get("model"):
            kwargs["model"] = self.config["model"]
        return LocalAgentConfig(**kwargs)

    async def _run(self, prompt, timeout, secret):
        try:
            from google.antigravity import Agent
        except ImportError as exc:
            raise AntigravityAdapterError(
                "install optional dependency google-antigravity for AGY SDK") from exc
        agent_config = self.build_local_config(secret)
        factory = self.agent_factory or Agent

        async def interact():
            async with factory(agent_config) as agent:
                response = await agent.chat(prompt)
                return await response.text()
        return await asyncio.wait_for(interact(), timeout=timeout)

    def complete(self, invocation):
        task, context, thread_path = invocation.task, invocation.context, invocation.thread_path
        if thread_path is not None:
            raise AntigravityAdapterError("AGY SDK does not accept Codex thread bindings")
        key_name = self.config.get("api_key_env")
        if not isinstance(key_name, str) or not key_name:
            raise AntigravityAdapterError("AGY SDK requires api_key_env")
        secret = self.environ.get(key_name)
        if not secret:
            raise AntigravityAdapterError(f"missing AGY SDK credential: {key_name}")
        timeout = self.config.get("timeout_seconds", 180)
        if type(timeout) not in (int, float) or timeout <= 0:
            raise AntigravityAdapterError("AGY SDK timeout must be positive")
        prompt = json.dumps({
            "task": task, "context": context,
            "instruction": instruction_for(task, forbid_tools=True),
        }, ensure_ascii=False, allow_nan=False)
        try:
            message = asyncio.run(self._run(prompt, timeout, secret))
            receipt = ProviderReceipt.capture(response_text=message)
            try:
                decision = decode_json_object(message)
            except AntigravityAdapterError as exc:
                raise AntigravityAdapterError(str(exc), receipt=receipt) from exc
            return ProviderResponse.create(decision, receipt=receipt)
        except (TimeoutError, asyncio.TimeoutError) as exc:
            raise AntigravityAdapterError("AGY SDK request timed out") from exc
