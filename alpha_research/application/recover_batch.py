"""Recover original positions through explicit read, settlement or retry capabilities."""

from dataclasses import replace
from uuid import uuid4

from alpha_research.domain.platform_failures import simulation_failure_code
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.simulation.members import verified_readback
from alpha_research.workflows.optimization.source import require_source_unchanged


def recovery_scope(grant, inputs):
    scope = inputs.get("scope")
    if (not isinstance(scope, dict) or scope.get("batch_id") != inputs["target"] or not scope.get("groups")
            or (scope.get("parent_research_id") or scope.get("research_id")) != grant.research_id):
        raise TaskStorageError("RECOVERY_AUTHORIZATION_REQUIRED")
    steps = scope.get("steps")
    allowed = [["tag"]]
    if inputs["command"] == "prestudy":
        allowed.append(["reconcile", "tag", "settle"])
    else:
        allowed.extend((["review"], ["reconcile", "tag", "review", "settle"]))
        if scope.get("parent_research_id"):
            allowed.append(["settle"])
        elif inputs["mode"] in {"case", "batch"}:
            allowed.append(["attribution", "settle"])
    if steps not in allowed:
        raise TaskStorageError("RECOVERY_AUTHORIZATION_REQUIRED")
    return scope


def original_batches(task_id, batches, scope):
    """A targeted recovery must still point to exactly the authorized original position."""
    offset = 0
    while True:
        rows = batches(task_id, offset=offset, limit=100)["rows"]
        for batch in rows:
            if scope is None:
                yield batch
            elif scope["batch_id"] == batch["batch_id"]:
                check_position(scope, batch)
                yield batch
                return
        if len(rows) < 100:
            if scope is not None:
                raise TaskStorageError("RECOVERY_TARGET_CHANGED")
            return
        offset += len(rows)


def recover_member(grant, scope, *, read, check_stop, tag=None, assess=None):
    """Single-member work requires neither redispatch nor a group completion service."""
    if len(scope["groups"]) != 1 or len(scope["groups"][0]["members"]) != 1:
        raise TaskStorageError("RECOVERY_AUTHORIZATION_REQUIRED")
    group, = scope["groups"]
    member, = group["members"]
    check_stop()
    grant = replace(grant, research_id=scope["research_id"])
    packet = verified_readback(read(grant.research_id, group["group_key"]))
    number = member["member_no"]
    if (type(number) is not int or not 1 <= number <= len(packet["results"])
            or packet["research_id"] != grant.research_id or packet["batch_id"] != scope["batch_id"]
            or packet["batch_revision"] != scope["batch_revision"] or packet["revision"] != group["unit_revision"]
            or any(packet[k] != group[k] for k in ("unit_id", "dispatch_id", "intent_id", "attempt_id", "group_sha",
                                                    "group_key", "readback_id", "branch_id"))):
        raise TaskStorageError("RECOVERY_TARGET_CHANGED")
    row = packet["results"][number - 1]
    if any(row[k] != member[k] for k in ("result_id", "alpha_id", "member_no", "key_sha", "tag_receipt_id")):
        raise TaskStorageError("RECOVERY_TARGET_CHANGED")
    if scope["steps"] == ["tag"] and tag and packet["effective_type"] == "REGULAR":
        return tag(grant, group["group_key"], result_id=row["result_id"])
    if scope["steps"] == ["review"] and assess and packet["kind"] != "diagnostic" and not row["review"]:
        return assess(packet, member_no=number)
    raise TaskStorageError("RECOVERY_AUTHORIZATION_REQUIRED")


def check_position(scope, batch):
    if (batch["batch_id"] != scope["batch_id"] or batch["research_id"] != scope["research_id"]
            or batch["revision"] != scope["batch_revision"]
            or sorted(batch["groups"]) != sorted(g["group_key"] for g in scope["groups"])):
        raise TaskStorageError("RECOVERY_TARGET_CHANGED")


def recover_remaining_results(grant, batch, *, read, complete_group, check_stop, assess):
    """Finish authorized siblings without reopening a position the user abandoned."""
    if batch.get("has_closed_groups") is False:
        return
    packets = [read(grant.research_id, key) for key in batch["groups"]]
    if not any(row.get("abandoned") for row in packets):
        return
    ready = []
    for original in packets:
        if original["abandoned"] or original["attempt_status"] not in {
            "SUBMITTED", "SUBMITTING", "UNKNOWN", "COMPLETE"
        }:
            continue
        check_stop()
        packet = complete_group(grant, original["group_key"])
        if packet["status"] == "READ_BACK" and packet["kind"] == "regular":
            ready.append(packet["group_key"])
    for key in ready:
        check_stop()
        assess(read(grant.research_id, key))
    raise TaskStorageError("BATCH_ABANDONED")


def recover_batch(grant, batch, *, generation, redispatch, collect):
    """Resume an existing formal generation. This path cannot construct new groups."""
    current = redispatch(grant, batch, dispatch_id=uuid4().hex)
    plan = generation(grant, current)
    keys = [g["key"] for g in plan["groups"]] if plan else []
    if (not keys or len(keys) != len(set(keys)) or len(keys) != len(current["groups"])
            or set(current["groups"]) != set(keys)):
        raise TaskStorageError("INCOMPLETE_GENERATION")
    packets = []
    for key in keys:
        packet = collect(grant, key)
        if (packet["research_id"], packet["batch_id"], packet["group_key"]) != (
                grant.research_id, current["batch_id"], key):
            raise TaskStorageError("RECOVERY_TARGET_CHANGED")
        if not packet.get("history_rejection_id"):
            packets.append(packet)
    return current, packets


def recover_intent(grant, batches, target, *, read, submit, reconcile, check_stop, read_source=None):
    """Only the identified original attempt can receive a proven-unsent retry."""
    for batch in batches:
        for key in batch["groups"]:
            original = read(grant.research_id, key)
            if target != str(original["intent_id"]):
                continue
            if original["attempt_status"] == "PROVEN_UNSENT" and not original.get("history_rejection_id"):
                check_stop()
                if (original["research_id"], original["batch_id"], original["group_key"]) != (
                        grant.research_id, batch["batch_id"], key):
                    raise TaskStorageError("RECOVERY_TARGET_CHANGED")
                if original["kind"] == "optimization":
                    if read_source is None:
                        raise TaskStorageError("RECOVERY_AUTHORIZATION_REQUIRED")
                    source = read_source(original["group"]["origin_alpha_id"], batch["region"])
                    require_source_unchanged(source, batch["source_properties_sha"])
                    check_stop()
                submit(grant, original, retry_attempt=original["attempt_id"])
            packet = reconcile(grant.research_id, key)
            if failure := simulation_failure_code(packet):
                raise TaskStorageError(failure)
            return packet
    raise TaskStorageError("RECOVERY_TARGET_CHANGED")
