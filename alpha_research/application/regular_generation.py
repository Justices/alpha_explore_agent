"""Regular generation consumes the first sealed field selection, including an empty one."""

from uuid import uuid4

from alpha_research.application.research_proposals import regular_proposal
from alpha_research.workflows.regular.scope_resolver import regular_settings
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.workflows.regular.batch_feedback import case_scope, request_key
from alpha_research.workflows.regular.contracts import FIXED_FIELD_PACKET_SIZE as FIELD_PACKET_SIZE


def _advisory(seed):
    if (seed.get("knowledge_contract") != "regular_advisory_v1"
            or not isinstance(seed.get("knowledge"), dict)
            or not isinstance(seed["knowledge"].get("items"), list)):
        raise TaskStorageError("GENERATION_INPUTS_CHANGED")
    hints = seed["knowledge"]
    profiles = seed["evidence"]
    if hints["items"] and (not profiles or any(
            fingerprint_json(record.get("evidence")) != hints.get("source_sha256")
            for record in profiles.values())):
        return {"status": "UNAVAILABLE", "reason": "PROFILE_SOURCE_MISMATCH", "items": [], "advisory_only": True}
    return hints


def _check_saved_groups(batch, groups):
    keys = [group["key"] for group in groups]
    if len(set(keys)) != len(keys) or not set(batch["groups"]).issubset(keys):
        raise TaskStorageError("UNEXPECTED_GROUP")


def sealed_groups(grant, batch, remaining, *, request, config, generation, checkpoint, context,
                  decisions_at, check_stop, history, knowledge):
    plan = generation(grant, batch)
    if plan:
        _check_saved_groups(batch, plan["groups"])
        for group in plan["groups"]:
            yield plan["settings"], group
        return
    progress = checkpoint(grant, batch)
    _check_saved_groups(batch, (group for part in progress["segments"] for group in part["groups"]))
    facts = context(grant, batch)
    seed = progress["input"]
    if seed is None:
        check_stop()
        hints = (knowledge(scope=batch, dataset_id=facts["dataset_id"], fields=facts["fields"]) if knowledge
                 else {"status": "NOT_FOUND", "items": [], "advisory_only": True})
        seed = checkpoint(grant, batch, offset=-1, checkpoint={
            "policy": "field_packets_10_v1", "pool_id": facts["pool_id"], "budget": remaining,
            "knowledge_contract": "regular_advisory_v1", "knowledge": hints,
            "prior_batch": history(batch),
            "settings_id": facts["settings_id"], "operators_id": facts["operators_id"]})
    if any(seed[k] != facts[k] for k in ("pool_id", "settings_id", "operators_id")):
        raise TaskStorageError("GENERATION_INPUTS_CHANGED")
    remaining = seed["budget"]
    advisory = _advisory(seed)
    prior = seed.get("prior_batch")
    if (not isinstance(prior, dict) or prior.get("scope") != case_scope(batch)
            or not isinstance(prior.get("observations"), list)):
        raise TaskStorageError("GENERATION_INPUTS_CHANGED")
    planned = {row["request_key"] for row in prior["observations"]}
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
                                                  prior=prior, planned=planned, knowledge=advisory)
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
