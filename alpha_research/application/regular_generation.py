"""Regular generation consumes the first sealed field selection, including an empty one."""

from uuid import uuid4

from alpha_research.application.database_proposals import regular_proposal, regular_settings
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.workflows.regular.batch_feedback import request_key
from alpha_research.workflows.regular.contracts import FIXED_FIELD_PACKET_SIZE as FIELD_PACKET_SIZE


def sealed_groups(grant, batch, remaining, *, request, config, generation, checkpoint, context,
                  decisions_at, check_stop, history):
    plan = generation(grant, batch)
    if plan:
        for group in plan["groups"]:
            yield plan["settings"], group
        return
    progress = checkpoint(grant, batch)
    facts = context(grant, batch)
    seed = progress["input"]
    if seed is None:
        check_stop()
        seed = checkpoint(grant, batch, offset=-1, checkpoint={
            "policy": "field_packets_10_v1", "pool_id": facts["pool_id"], "budget": remaining,
            "prior_batch": history(batch),
            "settings_id": facts["settings_id"], "operators_id": facts["operators_id"]})
    if any(seed[k] != facts[k] for k in ("pool_id", "settings_id", "operators_id")):
        raise TaskStorageError("GENERATION_INPUTS_CHANGED")
    remaining = seed["budget"]
    prior = seed.get("prior_batch")
    planned = {row["request_key"] for row in prior["observations"]} if prior else set()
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
                                                  evidence=seed["evidence"], remaining=remaining,
                                                  prior=prior, planned=planned)
            part = checkpoint(grant, batch, offset=offset, checkpoint={
                "offset": offset, "next": offset + len(fields), "fields": [f["id"] for f in fields],
                "settings": settings, "calls": decisions.calls, "unselected": rejected,
                "groups": [{"key": uuid4().hex, "variants": rows} for rows in families]})
        for group in part["groups"]:
            groups.append(group)
            planned.update(request_key(v["expression"], settings) for v in group["variants"])
            if remaining is not None:
                remaining -= len(group["variants"])
            yield settings, group
    generation(grant, batch, {"settings": settings, "groups": groups})
