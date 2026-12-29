"""Resolve an approved RA rule set separately from the observations being evaluated."""

from alpha_research.domain.optimization import source_properties
from alpha_research.state.fingerprint import fingerprint_json


RA_CHECK_NAMES = frozenset({
    "HIGH_TURNOVER", "LOW_TURNOVER", "LOW_FITNESS", "LOW_RETURNS", "LOW_SHARPE",
    "LOW_GLB_AMER_SHARPE", "LOW_GLB_APAC_SHARPE", "LOW_GLB_EMEA_SHARPE",
    "LOW_ASI_JPN_SHARPE", "IS_LADDER_SHARPE", "LOW_2Y_SHARPE",
    "LOW_SUB_UNIVERSE_SHARPE", "LOW_ROBUST_UNIVERSE_SHARPE",
    "LOW_AFTER_COST_ILLIQUID_UNIVERSE_SHARPE",
    "LOW_INVESTABILITY_CONSTRAINED_SHARPE", "LOW_ROBUST_UNIVERSE_RETURNS",
    "CONCENTRATED_WEIGHT",
})
CORRELATION_CHECKS = frozenset({"PROD_CORRELATION", "SELF_CORRELATION"})

# Keyed by workflow, effective type, region and delay. Only add rules with a verified
# authority reference and a full partition. A collection of observed names is not one.
APPROVED_RULES = {}


def classify(details, workflow):
    settings = details.get("settings") if isinstance(details, dict) else None
    settings = settings if isinstance(settings, dict) else {}
    block = details.get("is") if isinstance(details, dict) else None
    checks = block.get("checks") if isinstance(block, dict) else None
    scope = (workflow, details.get("type") if isinstance(details, dict) else None,
             settings.get("region"), settings.get("delay"))
    rule = APPROVED_RULES.get(scope) if all(isinstance(v, str) for v in scope[:3]) and type(scope[3]) is int else None
    pending, failed, found = [], [], {}
    if not isinstance(checks, list):
        pending.append("checks_unavailable")
        checks = []
    for row in checks:
        if not isinstance(row, dict) or not isinstance(row.get("name"), str) or not row["name"]:
            pending.append("check_unreadable")
            continue
        found.setdefault(row["name"], []).append(str(row.get("result") or "").upper())
    required = set((rule or {}).get("required", ()))
    excluded = set((rule or {}).get("excluded", ()))
    indirect = set((rule or {}).get("other_checks", ())) | CORRELATION_CHECKS
    if (not rule or not rule.get("reference") or not required or required & excluded
            or required | excluded != RA_CHECK_NAMES or indirect & RA_CHECK_NAMES):
        pending.append("ra_applicability_unverified")
    for name in sorted(required | found.keys()):
        observed = found.get(name, ())
        if name in indirect:
            continue
        if name not in RA_CHECK_NAMES:
            pending.append("unknown_check:" + name)
        elif name in excluded:
            pending.append("unexpected_check:" + name)
        elif len(observed) != 1:
            pending.append(("duplicate_check:" if observed else "missing_check:") + name)
        elif observed[0] in ("FAIL", "WARNING"):
            failed.append(name)
        elif observed[0] != "PASS":
            pending.append("unsettled_check:" + name)
    return {"scope": list(scope), "reference": (rule or {}).get("reference"),
            "required": sorted(required), "excluded": sorted(excluded), "independent": sorted(indirect),
            "pending": pending, "failed": failed,
            "state": "fail" if failed else "pending" if pending else "pass"}


def projection(details, applicability):
    """Read order is irrelevant. Every measured and eligibility field is significant."""
    fields = {key: details.get(key) for key in ("is", "os", "stage", "status", "classifications", "tags")}
    block = fields.get("is")
    if isinstance(block, dict) and isinstance(block.get("checks"), list):
        fields["is"] = dict(block, checks=sorted(block["checks"], key=fingerprint_json))
    return fingerprint_json(dict(version=1, source=source_properties(details), applicability=applicability, **fields))
