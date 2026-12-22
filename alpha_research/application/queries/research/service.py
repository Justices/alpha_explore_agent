"""Application service for the local, read-only status projection."""


from alpha_research.config import DEFAULT_CONFIG


def policy_projection(current_policy):
    return {
        "status": "available",
        "version": "preferred-v1",
        "candidate": DEFAULT_CONFIG["gate"],
        "preferred": DEFAULT_CONFIG["preferred"],
        "policy_sha256": current_policy,
    }
