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
    effective.setdefault("task_roles", {})["model_probe"] = role
    selected = RoleRoutingConfig.parse(effective).resolve("model_probe")
    return effective, {
        "role": role,
        "backend": selected.backend_name,
        "provider": selected.backend["provider"],
        "model": selected.backend.get("model"),
    }

def verify_probe(reply):
    """A readiness receipt grants no tools and cannot carry additional instructions."""
    if not isinstance(reply, dict) or set(reply) != {"ready", "contract"} or (
        reply["ready"] is not True or reply["contract"] != "model_probe_v1"
    ):
        raise ModelProbeError("CONTRACT_MISMATCH")
    return reply


def offline_probe(journal, research_id, roles, invoke):
    """Execute only injected mock probes, one saved attempt per selected role."""
    from alpha_research.agents.model_contracts import ProviderRequest
    from alpha_research.state.sealed import is_sealed_state

    if not roles or len(set(roles)) != len(roles) or any(
        role not in {"research_lead", "research_executor"} for role in roles
    ):
        raise ModelProbeError("Invalid probe roles")
    request = {"research_id": research_id, "roles": list(roles), "operation": "model_probe_v1"}
    with journal.claim(research_id):
        state = journal.read(research_id)
        if state is None:
            state = {"mode": "offline_mock", "request": request, "attempts": [], "status": "READY"}
        elif not is_sealed_state(state) or state["request"] != request or state["status"] != "COMPLETE":
            raise ModelProbeError("Exact settled probe required")
        else:
            return state
        for role in roles:
            state["attempts"].append({"role": role})
            state["status"] = "IN_FLIGHT"
            journal.save(state)
            invocation = ProviderRequest.create("model_probe", {"no_tools": True, "role": role})
            reply = invoke(invocation)
            try:
                state["attempts"][-1]["response"] = verify_probe(reply.decision)
            except ModelProbeError:
                state["status"] = "CONTRACT_MISMATCH"
                journal.save(state)
                raise
            state["status"] = "COMPLETE" if role == roles[-1] else "PARTIAL"
            journal.save(state)
        return state
