import copy

from alpha_research.agents.configuration import RoleRoutingConfig

class ModelProbeError(ValueError):
    pass

_PROBE_POLICY = {"max_calls": 1, "max_reported_tokens": 2048, "failover": "manual"}

def prepare_probe(model_config, *, role):
    if role not in {"research_lead", "research_executor"}:
        raise ModelProbeError(
            "model probe role must be research_lead or research_executor"
        )
    routing = RoleRoutingConfig.parse(model_config)
    if role not in routing.roles:
        raise ModelProbeError("selected role does not exist")
    effective = copy.deepcopy(model_config)
    effective["task_roles"]["model_probe"] = role
    selected = RoleRoutingConfig.parse(effective).resolve("model_probe")
    return effective, {
        "role": role,
        "backend": selected.backend_name,
        "provider": selected.backend["provider"],
        "model": selected.backend.get("model"),
    }
