"""Pure Candidate and Preferred policies bound to one immutable configuration."""

from alpha_research.qualification.gates import (
    evaluate_candidate,
    ra_correlation_check_state,
    RA_CHECK_NAMES,
)
from alpha_research.qualification.preferred import evaluate_preferred
from alpha_research.qualification.pool import policy_hash


def _candidate_status(failures, pending, fallback="EVIDENCE_PENDING"):
    if any(item.startswith("ra:") or item == "ra_fail_count" for item in failures):
        return "RA_FAILED"
    if any(item.startswith("pairwise:") for item in failures):
        return "PAIRWISE_CONFLICT"
    if any(item.startswith("platform_check:") for item in failures):
        return "PLATFORM_CHECK_FAILED"
    if any(
        "correlation" in item or item.startswith("local_self_") for item in failures
    ):
        return "CORR_REJECTED"
    if failures:
        return "METRICS_FAILED"
    if pending:
        return (
            fallback
            if fallback not in {"CANDIDATE", "PREFERRED", None}
            else "EVIDENCE_PENDING"
        )
    return fallback or "CANDIDATE"


class CandidatePolicy:
    def __init__(self, snapshot):
        self.snapshot = snapshot
        self.sha256 = policy_hash(snapshot.configuration)

    @property
    def gate_thresholds(self):
        return self.snapshot.configuration.get("gate") or {}

    def evaluate(self, evidence):
        values = evidence.values
        details = values["details"]
        correlations, pairwise = values["correlations"], values["pairwise"]
        expected_pairwise_ids = values["expected_pairwise_ids"]
        external_failures, external_pending = (
            values["external_failures"],
            values["external_pending"],
        )
        external_status = values["external_status"]
        ra_state = ra_correlation_check_state(details)
        if ra_state != "pass":
            correlations, pairwise = None, None
        settings = (
            details.get("settings") if isinstance(details.get("settings"), dict) else {}
        )
        is_data = details.get("is") if isinstance(details.get("is"), dict) else {}
        gate = evaluate_candidate(
            details,
            {"checks": is_data.get("checks")},
            settings.get("region"),
            self.snapshot.configuration,
            correlations=correlations,
            pairwise=pairwise or {},
            expected_pairwise_ids=expected_pairwise_ids or [],
        )
        gate["failures"] = sorted(
            set(gate.get("failures", []) + (external_failures or []))
        )
        gate["pending"] = sorted(
            set(gate.get("pending", []) + (external_pending or []))
        )
        if ra_state == "fail":
            gate["status"] = "RA_FAILED"
            gate["failures"] = sorted(set(gate["failures"] + ["ra_fail_count"]))
        elif ra_state != "pass":
            # A downstream platform status must never hide an unsettled RA gate.
            gate["status"] = (
                "RA_UNAVAILABLE" if ra_state == "unavailable" else "EVIDENCE_PENDING"
            )
            gate["pending"] = sorted(
                set(gate["pending"] + ["ra_checks_unsettled_or_unavailable"])
            )
        elif gate["failures"] or gate["pending"]:
            gate["status"] = (
                "PAIRWISE_CONFLICT"
                if any(item.startswith("pairwise:") for item in gate["failures"])
                else "CORR_REJECTED"
                if any(
                    "correlation" in item or item.startswith("local_self_")
                    for item in gate["failures"]
                )
                else "METRICS_FAILED"
                if gate["failures"]
                else external_status
                if external_status
                in {
                    "PENDING_FULL_AUDIT",
                    "ROBUSTNESS_REVIEW",
                    "TRADEOFF_REVIEW",
                    "REVIEW_PENDING",
                    "CHECKS_PENDING",
                    "PAIRWISE_PENDING",
                    "PENDING_FULL_GATE",
                    "RA_UNAVAILABLE",
                    "POLICY_STALE",
                    "EVALUATION_PENDING",
                    "EVIDENCE_PENDING",
                }
                else "EVIDENCE_PENDING"
            )
        return self.finalize(details, gate)

    def finalize(self, details, gate):
        extra_failures, extra_pending = self._platform_check_findings(details)
        failures = sorted(set(gate.get("failures", []) + extra_failures))
        pending = sorted(set(gate.get("pending", []) + extra_pending))
        return {
            **gate,
            "failures": failures,
            "pending": pending,
            "status": _candidate_status(
                failures, pending, fallback=gate.get("status", "EVIDENCE_PENDING")
            ),
        }

    @staticmethod
    def _platform_check_findings(details):
        is_data = details.get("is") if isinstance(details, dict) else None
        checks = is_data.get("checks") if isinstance(is_data, dict) else None
        failures, pending = [], []
        if not isinstance(checks, list):
            return [], ["platform_checks_unavailable"]
        for row in checks:
            if not isinstance(row, dict) or not isinstance(row.get("name"), str):
                pending.append("platform_check_unreadable")
                continue
            if row["name"] in RA_CHECK_NAMES:
                continue
            result = str(row.get("result") or "").upper()
            if result == "FAIL":
                failures.append("platform_check:" + row["name"])
            elif result != "PASS":
                pending.append("platform_check_pending:" + row["name"])
        return failures, pending


class PreferredPolicy:
    def __init__(self, snapshot):
        self.snapshot = snapshot

    def evaluate(self, details, candidate_status):
        return evaluate_preferred(
            details,
            candidate_status=candidate_status,
            config=self.snapshot.configuration,
        )
