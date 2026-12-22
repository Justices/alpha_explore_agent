import re

from datetime import datetime, timedelta, timezone

from alpha_research.errors import ResearchControlError

SCHEMA_VERSION = 2

CONTEXT = b"alpha_research/brain-simulation-scope/v2:"

VERIFY_KEY_ENV = "ALPHA_RESEARCH_SIMULATION_SCOPE_VERIFY_KEY"

HEX32 = re.compile(r"[0-9a-f]{32}\Z")

HEX64 = re.compile(r"[0-9a-f]{64}\Z")

IDENTIFIER = re.compile(r"[A-Za-z0-9_-]{1,80}\Z")

SCOPE_FIELDS = frozenset(("region", "delay", "universe", "instrument_type"))

CLAIMS = frozenset((
    "schema_version", "authorization_id", "issuer", "operation",
    "task_id", "workflow", "request_sha256", "proposal_sha256",
    "model_profile_sha256", "model_governance_policy_sha256",
    "research_id", "run_id", "batch_id", "simulation_sha256",
    "scope", "max_attempts", "issued_at", "expires_at",
))

EXPECTED_PREFIX = {
    "regular": "regular:campaign:",
    "super": "super:",
    "optimization": "optimization:",
}

def _parse_time(value):
    if not isinstance(value, str):
        raise ResearchControlError("Simulation receipt timestamp invalid")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ResearchControlError("Simulation receipt timestamp invalid") from exc
    if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0):
        raise ResearchControlError("Simulation receipt timestamp must use UTC")
    return parsed.astimezone(timezone.utc)

def _validate_plan(task, plan):
    if not isinstance(plan, dict) or set(plan) != {
            "research_id", "run_id", "batch_id", "request", "settings"}:
        raise ResearchControlError("Simulation plan manifest invalid")
    workflow = task["workflow"]
    if workflow not in EXPECTED_PREFIX or workflow == "regular":
        # Regular uses a different campaign batch/Intent contract.
        raise ResearchControlError("Simulation scope supports Super/Optimization only")
    rid = plan["research_id"]
    if (not isinstance(rid, str)
            or re.fullmatch(re.escape(EXPECTED_PREFIX[workflow]) +
                            r"[0-9a-f]{32}", rid) is None):
        raise ResearchControlError("Simulation Research ID scope invalid")
    for key in ("run_id", "batch_id"):
        if (not isinstance(plan[key], str)
                or IDENTIFIER.fullmatch(plan[key]) is None):
            raise ResearchControlError("Simulation run/batch ID invalid")
    if not isinstance(plan["request"], dict) or not isinstance(plan["settings"], dict):
        raise ResearchControlError("Simulation request/settings must be objects")
    scope = {key: plan["settings"].get(key) for key in SCOPE_FIELDS}
    if (not isinstance(scope["region"], str)
            or not isinstance(scope["universe"], str)
            or not IDENTIFIER.fullmatch(scope["region"])
            or not IDENTIFIER.fullmatch(scope["universe"])
            or scope["instrument_type"] != "EQUITY"
            or type(scope["delay"]) is not int
            or scope["delay"] not in (0, 1)):
        raise ResearchControlError("Simulation scope invalid")
    task_request = task["request"]
    for key in ("region", "delay", "universe"):
        pinned = task_request.get(key)
        # A broad/unset scope MUST NOT be enlarged by a receipt.
        if pinned is None or pinned != scope[key]:
            raise ResearchControlError("Simulation scope not pinned in prepared task")
    return scope
