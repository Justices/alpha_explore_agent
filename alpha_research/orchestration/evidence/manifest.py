import copy

import re

from alpha_research.errors import ResearchControlError

from alpha_research.orchestration.contracts.task import is_fresh_research_task

from alpha_research.orchestration.authorization.scope import _validate_plan

_HEX32 = re.compile(r"[0-9a-f]{32}\Z")

_VERSION = 1

_STATUS = "GENERATED_LOCAL_NOT_AUTHORIZED"

def _validate_candidate(task, candidate):
    if not is_fresh_research_task(task):
        raise ResearchControlError("Agent manifest requires a fresh unexecuted Task")
    if not isinstance(candidate, dict) or set(candidate) != {
        "run_id",
        "batch_id",
        "request",
        "settings",
    }:
        raise ResearchControlError(
            "Agent output must contain run_id, batch_id, request and settings"
        )
    rid = candidate["run_id"]
    if not isinstance(rid, str) or _HEX32.fullmatch(rid) is None:
        raise ResearchControlError("Agent run_id must be 32 lowercase hex characters")
    if not isinstance(candidate["batch_id"], str) or not re.fullmatch(
        r"[A-Za-z0-9_-]{1,80}", candidate["batch_id"]
    ):
        raise ResearchControlError("Agent batch_id invalid")
    if not isinstance(candidate["request"], dict) or not candidate["request"]:
        raise ResearchControlError("Agent candidate request is empty")
    if task["workflow"] == "super":
        for field in ("selection", "combo"):
            value = candidate["request"].get(field)
            if not isinstance(value, str) or not value.strip():
                raise ResearchControlError("Super candidate missing " + field)
    elif not (
        isinstance(candidate["request"].get("selection"), str)
        and bool(candidate["request"]["selection"].strip())
        and isinstance(candidate["request"].get("combo"), str)
        and bool(candidate["request"]["combo"].strip())
        and candidate["request"].get("origin_alpha_id")
        == task["request"].get("alpha_id")
    ) and not (
        isinstance(candidate["request"].get("variants"), list)
        and candidate["request"]["variants"]
        and candidate["request"].get("origin_alpha_id")
        == task["request"].get("alpha_id")
    ):
        raise ResearchControlError("Optimization candidate source/expression invalid")
    manifest = {
        "research_id": task["workflow"] + ":" + rid,
        "run_id": rid,
        "batch_id": candidate["batch_id"],
        "request": copy.deepcopy(candidate["request"]),
        "settings": copy.deepcopy(candidate["settings"]),
    }
    _validate_plan(task, manifest)
    return manifest
