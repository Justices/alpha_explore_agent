"""Versioned stable-prefix rendering for all research model transports."""
import hashlib
import json

from alpha_research.integrations.model.prompts import instruction_for

PROMPT_LAYOUT_VERSION = "stable_prefix_v1"
_STABLE_CONTEXT_KEYS = ("dataset_id", "scope", "research_type", "dataset_description",
                        "simulation_settings", "operator_catalog", "vector_adapters",
                        "semantic_contract", "signal_research_version",
                        "ppa_expression_limits", "review_contract")


def render_prompt(task, context, *, forbid_tools=False):
    """Preserve complete logical content and list order; move dynamic inputs last."""
    source = json.loads(json.dumps(context, sort_keys=True, ensure_ascii=False, allow_nan=False))
    stable = {key: source.pop(key) for key in _STABLE_CONTEXT_KEYS if key in source}
    if "knowledge_pack" in source and isinstance(source["knowledge_pack"], dict):
        pack = source.pop("knowledge_pack")
        stable["knowledge_pack"] = {
            **({"l1_rules": pack.pop("l1_rules")} if "l1_rules" in pack else {}),
            **pack,
        }
    return json.dumps({"instruction": instruction_for(task, forbid_tools=forbid_tools, context=context),
                       "task": task, "context": {**stable, **source}},
                      ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def prompt_metadata(prompt):
    data = prompt.encode("utf-8")
    return {"layout": PROMPT_LAYOUT_VERSION, "prompt_bytes": len(data),
            "prompt_sha256": hashlib.sha256(data).hexdigest()}
