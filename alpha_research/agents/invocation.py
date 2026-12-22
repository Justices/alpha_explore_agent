"""Normalize provider usage and bind each model request to its route and policy."""

from alpha_research.agents.model_contracts import (
    ProviderReceipt,
)
import hashlib

from alpha_research.state.fingerprint import canonical_json_bytes as _json_bytes
from alpha_research.integrations.model.prompts import task_instruction
from alpha_research.integrations.model.prompts import KNOWLEDGE_POLICY
from alpha_research.integrations.model.prompt_layout import PROMPT_LAYOUT_VERSION


def provider_usage(receipt):
    usage = receipt.usage if isinstance(receipt, ProviderReceipt) else None
    if not isinstance(usage, dict):
        return None, None
    prompt = usage.get("prompt_tokens", usage.get("input_tokens"))
    completion = usage.get("completion_tokens", usage.get("output_tokens"))
    return (
        prompt
        if isinstance(prompt, int) and not isinstance(prompt, bool)
        else None,
        completion
        if isinstance(completion, int) and not isinstance(completion, bool)
        else None,
    )


def model_route_digest(task, context, selected_role, selected_backend, config):
    route_sha = None
    if selected_role is not None:
        identity = {
            "task": task,
            "role": selected_role,
            "backend_name": selected_backend,
            "backend": config,
            "instruction": task_instruction(task, context),
            "knowledge_policy": KNOWLEDGE_POLICY,
            **({"prompt_layout": PROMPT_LAYOUT_VERSION} if config.get("provider") in
               ("codex_cli", "claude_cli", "openai_sdk", "antigravity_sdk") else {}),
        }
        route_sha = hashlib.sha256(_json_bytes(identity)).hexdigest()
    return route_sha
