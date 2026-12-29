"""Regular generation consumes the first sealed field selection, including an empty one."""

from uuid import uuid4

from alpha_research.application.database_proposals import regular_proposal, regular_settings
from alpha_research.domain.task_execution import TaskStorageError

FIELD_PACKET_SIZE = 10


def sealed_groups(grant, batch, remaining, *, request, config, generation, checkpoint, context,
                  decisions_at, check_stop):
    plan = generation(grant, batch)
    if plan:
        for group in plan["groups"]:
            yield plan["settings"], group
        return
    progress = checkpoint(grant, batch)
    facts = context(grant, batch)
    seed = progress["input"]
    if seed is None:
        seed = checkpoint(grant, batch, offset=-1, checkpoint={
            "policy": "field_packets_10_v1", "pool_id": facts["pool_id"], "budget": remaining,
            "settings_id": facts["settings_id"], "operators_id": facts["operators_id"]})
    if any(seed[k] != facts[k] for k in ("pool_id", "settings_id", "operators_id")):
        raise TaskStorageError("GENERATION_INPUTS_CHANGED")
    remaining = seed["budget"]
    segments = {s["offset"]: s for s in progress["segments"]}
    groups = []
    choices = decisions_at("settings")
    settings = (segments[0]["settings"] if segments else
                regular_settings(config, request["objective"], choices, batch, facts))
    for offset in range(0, len(facts["fields"]), FIELD_PACKET_SIZE):
        check_stop()
        part = segments.get(offset)
        if part is None:
            fields = facts["fields"][offset:offset + FIELD_PACKET_SIZE]
            decisions = decisions_at(f"fields:{offset}")
            families, rejected = regular_proposal(decisions, request, facts, settings, fields=fields,
                                                  evidence=seed["evidence"], remaining=remaining)
            part = checkpoint(grant, batch, offset=offset, checkpoint={
                "offset": offset, "next": offset + len(fields), "fields": [f["id"] for f in fields],
                "settings": settings, "calls": decisions.calls, "unselected": rejected,
                "groups": [{"key": uuid4().hex, "variants": rows} for rows in families]})
        for group in part["groups"]:
            groups.append(group)
            if remaining is not None:
                remaining -= len(group["variants"])
            yield settings, group
    generation(grant, batch, {"settings": settings, "groups": groups})
