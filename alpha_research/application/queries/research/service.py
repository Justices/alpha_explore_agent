"""Application service for the local, read-only status projection."""


from alpha_research.qualification.pool import policy_hash


def policy_projection(config):
    return {
        "status": "available",
        "version": "preferred-v1",
        "candidate": config["gate"],
        "preferred": config["preferred"],
        "policy_sha256": policy_hash(config),
    }
