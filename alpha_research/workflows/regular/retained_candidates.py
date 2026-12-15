"""Revalidate retained candidates using their bound evidence and current audits."""

from alpha_research.simulation.ports import PlatformCasePort

from alpha_research.workflows.regular.batch_repository import BatchRepository
import json
from copy import deepcopy
from pathlib import Path

from alpha_research.qualification.gates import (
    evaluate_candidate,
    local_self_correlation_state,
    parse_correlations,
    prefilter_ra_details,
)
from alpha_research.qualification.ppa import ppa_gate_kwargs
from alpha_research.state.store import atomic_write_json, verify_prereg
from alpha_research.workflows.regular.errors import ResearchError


class RetainedCandidateService:
    """Own retained-candidate refresh without access to the parent Agent."""

    def __init__(
        self, *, gateway, config, runs_root, case_evidence, decisions, receipts
    ):
        self.gateway = gateway
        self.config = deepcopy(config)
        self.runs_root = Path(runs_root).resolve()
        self.case_evidence = case_evidence
        self.decisions = decisions
        self.receipts = receipts

    def refresh_retained(self, contenders, current_ids, scope, self_limit, batch_dir):
        """Recheck retained candidates before using them in the active review pool."""
        gateway = PlatformCasePort(
            self.gateway, BatchRepository(batch_dir).platform_binding()
        )
        evidence, unresolved = {}, []
        for alpha_id, item in contenders.items():
            if alpha_id in current_ids or item.get("local_self_rejected"):
                continue
            details = None
            try:
                details = gateway.call("get_alpha_details", alpha_id=alpha_id)
                settings = (
                    details.get("settings") if isinstance(details, dict) else None
                )
                if (
                    not isinstance(details, dict)
                    or details.get("id") != alpha_id
                    or details.get("type") != "REGULAR"
                    or not isinstance(settings, dict)
                    or settings.get("instrumentType") != "EQUITY"
                    or any(
                        settings.get(key) != scope.get(key)
                        for key in ("region", "universe", "delay")
                    )
                    or type(settings.get("delay")) is not int
                ):
                    raise ResearchError(
                        "retained contender scope is unavailable or changed"
                    )
                is_data = details.get("is")
                checks = {
                    "checks": is_data.get("checks")
                    if isinstance(is_data, dict)
                    else None
                }
                verdict = evaluate_candidate(
                    details, checks, scope["region"], self.config
                )
                entry = {"details": details, "ra_fail_count": verdict["ra_fail_count"]}
                item["retained_unverified"] = False
                if verdict["ra_fail_count"]:
                    item["ra_rejected"] = True
                    self.case_evidence.register_alpha_state(
                        alpha_id,
                        {
                            "state": "RA_FAILED",
                            "ra_fail_count": verdict["ra_fail_count"],
                            "ra_readable": True,
                            "self_corr_max": self_limit,
                        },
                    )
                    if item.get("status") != "PAIRWISE_CONFLICT":
                        item["status"] = "RA_FAILED"
                    entry["status"] = "ra_failed"
                elif not verdict["correlation_allowed"]:
                    raise ResearchError("retained contender RA checks are unavailable")
                else:
                    if item.get("ra_rejected") or item.get("status") == "RA_FAILED":
                        item["status"] = "EVIDENCE_PENDING"
                    item["ra_rejected"] = False
                    state = {
                        "state": "RA_PASSED",
                        "ra_fail_count": 0,
                        "ra_readable": True,
                        "self_corr_max": self_limit,
                    }
                    self.case_evidence.register_alpha_state(alpha_id, state)
                    try:
                        local_self = gateway.call(
                            "check_local_self_correlation",
                            alpha_id=alpha_id,
                            self_corr_max=self_limit,
                            batch_id=Path(batch_dir).name,
                        )
                    except Exception as exc:
                        local_self = {
                            "status": "pending",
                            "reason": type(exc).__name__,
                            "limit": self_limit,
                        }
                    latest = prefilter_ra_details(alpha_id, details, local_self)
                    if isinstance(local_self, dict) and "ra_details" in local_self:
                        details = latest
                        is_data = details.get("is")
                        checks = {
                            "checks": is_data.get("checks")
                            if isinstance(is_data, dict)
                            else None
                        }
                        verdict = evaluate_candidate(
                            details, checks, scope["region"], self.config
                        )
                        entry["prefilter_details"] = details
                        entry["ra_fail_count"] = verdict["ra_fail_count"]
                        if verdict["ra_fail_count"]:
                            item["ra_rejected"] = True
                            if item.get("status") != "PAIRWISE_CONFLICT":
                                item["status"] = "RA_FAILED"
                            self.case_evidence.register_alpha_state(
                                alpha_id,
                                {
                                    "state": "RA_FAILED",
                                    "ra_fail_count": verdict["ra_fail_count"],
                                    "ra_readable": True,
                                    "self_corr_max": self_limit,
                                },
                            )
                            entry.update(
                                {"status": "ra_failed", "local_self": local_self}
                            )
                            evidence[alpha_id] = entry
                            continue
                        if not verdict["correlation_allowed"]:
                            raise ResearchError(
                                "retained contender RA checks changed or are unavailable"
                            )
                    state["local_self"] = local_self
                    self.case_evidence.register_alpha_state(alpha_id, state)
                    local_state = local_self_correlation_state(local_self, self_limit)
                    item["local_self_rejected"] = local_state == "fail"
                    if local_state == "fail":
                        item["status"] = "CORR_REJECTED"
                    elif local_state == "pending" or any(
                        value.startswith("ra_pending:") for value in verdict["pending"]
                    ):
                        if item.get("status") == "CANDIDATE":
                            item["status"] = "EVIDENCE_PENDING"
                    entry.update({"status": local_state, "local_self": local_self})
                evidence[alpha_id] = entry
            except Exception as exc:
                item["retained_unverified"] = True
                self.case_evidence.register_alpha_state(
                    alpha_id,
                    {
                        "state": "RA_UNAVAILABLE",
                        "ra_fail_count": None,
                        "ra_readable": False,
                        "self_corr_max": self_limit,
                    },
                )
                if item.get("status") == "CANDIDATE":
                    item["status"] = "EVIDENCE_PENDING"
                evidence[alpha_id] = {
                    "status": "unavailable",
                    "error_type": type(exc).__name__,
                    "details": details,
                }
                unresolved.append(alpha_id)
        if evidence:
            atomic_write_json(
                Path(batch_dir) / "retained_correlation_precheck.json", evidence
            )
        return unresolved, evidence

    def reaudit_retained(
        self, contenders, current_ids, prechecks, scope, batch_dir, unresolved
    ):
        """Re-establish every retained Candidate from current and bound evidence."""
        gateway = PlatformCasePort(
            self.gateway, BatchRepository(batch_dir).platform_binding()
        )
        identity = BatchRepository(batch_dir).decision_identity()
        candidates = [
            alpha_id
            for alpha_id, item in contenders.items()
            if alpha_id not in current_ids
            and item.get("reaudit_required")
            and item.get("status") != "PAIRWISE_CONFLICT"
            and not item.get("local_self_rejected")
            and not item.get("ra_rejected")
            and not item.get("retained_unverified")
        ]
        if not candidates:
            return
        context = json.loads(
            (Path(batch_dir) / "batch_context.json").read_text(encoding="utf-8")
        )
        current_case = {
            "case_key": context.get("platform_case_key"),
            "run_id": context.get("platform_run_id"),
        }
        if not all(isinstance(value, str) and value for value in current_case.values()):
            raise ResearchError(
                "current case runner is unavailable for retained re-audit"
            )
        reaudits = {}
        for alpha_id in candidates:
            item = contenders[alpha_id]
            if item.get("status") == "PAIRWISE_CONFLICT":
                continue
            verdict = None
            ra_rechecked = False
            try:
                prior_dir = Path(item["batch"]).resolve()
                if not prior_dir.is_relative_to(self.runs_root.resolve()):
                    raise ResearchError("retained batch is outside this research root")
                prereg_path = prior_dir / "prereg.json"
                state = json.loads(
                    (prior_dir / "state.json").read_text(encoding="utf-8")
                )
                if not verify_prereg(prereg_path, state):
                    raise ResearchError("retained pre-registration changed")
                prereg = json.loads(prereg_path.read_text(encoding="utf-8"))
                prior = json.loads(
                    (prior_dir / "results.json").read_text(encoding="utf-8")
                )
                intent = json.loads(
                    (prior_dir / "simulation_intent.json").read_text(encoding="utf-8")
                )
                alpha_ids = prior.get("alpha_ids")
                variants = prereg.get("variants")
                if (
                    intent.get("status") != "READ_BACK"
                    or not isinstance(alpha_ids, list)
                    or len(alpha_ids) != len(set(alpha_ids))
                    or alpha_id not in alpha_ids
                    or not isinstance(variants, list)
                    or len(variants) != len(alpha_ids)
                ):
                    raise ResearchError("retained batch result does not bind the Alpha")
                variant = variants[alpha_ids.index(alpha_id)]
                expression = (
                    variant.get("expression") if isinstance(variant, dict) else None
                )
                prior_readback = (prior.get("readback") or {}).get(alpha_id)
                prior_details = (
                    prior_readback.get("details")
                    if isinstance(prior_readback, dict)
                    else None
                )
                prior_code = (
                    (prior_details.get("regular") or {}).get("code")
                    if isinstance(prior_details, dict)
                    else None
                )
                if not isinstance(expression, str) or prior_code != expression:
                    raise ResearchError(
                        "retained expression is not bound to its pre-registration"
                    )
                prereg = {**prereg, "variants": [variant]}
                self_limit = self.config["gate"]["self_corr_max"]
                state = {
                    "state": "RA_PASSED",
                    "ra_fail_count": 0,
                    "ra_readable": True,
                    "self_corr_max": self_limit,
                }
                self.case_evidence.register_alpha_state(alpha_id, state)
                local_self = gateway.call(
                    "check_local_self_correlation",
                    alpha_id=alpha_id,
                    self_corr_max=self_limit,
                    batch_id=Path(batch_dir).name,
                )
                previous = ((prechecks.get(alpha_id) or {}).get("prefilter_details")
                            or (prechecks.get(alpha_id) or {}).get("details"))
                detail = prefilter_ra_details(alpha_id, previous, local_self)
                if not isinstance(detail, dict) or detail.get("id") != alpha_id:
                    raise ResearchError("retained live read-back is unavailable")
                checks = {"checks": (detail.get("is") or {}).get("checks")}
                other_ids = [
                    other
                    for other, row in contenders.items()
                    if other != alpha_id
                    and other not in current_ids
                    and not row.get("local_self_rejected")
                    and not row.get("ra_rejected")
                    and not row.get("retained_unverified")
                ]
                raw, correlations = None, None
                verdict = evaluate_candidate(
                    detail,
                    checks,
                    scope["region"],
                    self.config,
                    expected_pairwise_ids=other_ids,
                    operator_count=(prereg.get("operator_counts") or {}).get(
                        expression
                    ),
                    local_self=local_self,
                    **ppa_gate_kwargs(prereg, expression),
                )
                # The second prefilter can discover a newly failed/pending
                # RA after refresh_retained. Commit that state before any PC/SC.
                if not verdict["correlation_allowed"]:
                    failed = verdict["ra_fail_count"]
                    item["ra_rejected"] = bool(failed)
                    item["retained_unverified"] = not bool(failed)
                    if not failed and alpha_id not in unresolved:
                        unresolved.append(alpha_id)
                    state = {"state": "RA_FAILED" if failed else "RA_UNAVAILABLE",
                             "ra_fail_count": failed if failed else None,
                             "ra_readable": bool(failed), "self_corr_max": self_limit}
                else:
                    state["local_self"] = local_self
                self.case_evidence.register_alpha_state(alpha_id, state)
                ra_rechecked = True
                if (verdict["correlation_allowed"]
                        and local_self_correlation_state(local_self, self_limit) == "pass"):
                    raw = gateway.call(
                        "check_correlation",
                        alpha_id=alpha_id,
                        contender_ids=other_ids,
                        self_corr_max=self_limit,
                        batch_id=Path(batch_dir).name,
                    )
                    correlations = parse_correlations(raw, other_ids)
                verdict = evaluate_candidate(
                    detail,
                    checks,
                    scope["region"],
                    self.config,
                    correlations=correlations,
                    pairwise=(correlations or {}).get("pairwise"),
                    expected_pairwise_ids=other_ids,
                    operator_count=(prereg.get("operator_counts") or {}).get(
                        expression
                    ),
                    local_self=local_self,
                    **ppa_gate_kwargs(prereg, expression),
                )
                verdict["correlations"] = correlations
                verdict["local_self_correlation"] = local_self
                readback = {
                    "details": detail,
                    "checks": checks,
                    "local_self_correlation": local_self,
                    "correlation_raw": raw,
                }
                if unresolved:
                    verdict["pending"].extend(
                        "retained_contender_unverified:" + other
                        for other in unresolved
                        if other != alpha_id
                    )
                    if verdict["pending"] and verdict["status"] == "CANDIDATE":
                        verdict["status"] = "EVIDENCE_PENDING"
                if verdict["status"] == "CANDIDATE":
                    review = (
                        _decision := self.decisions.decide(
                            "review_candidate",
                            {
                                "objective": prereg["objective"],
                                "dataset_id": prereg["dataset_id"],
                                "scope": prereg["scope"],
                                "preregistration": prereg,
                                "alpha_id": alpha_id,
                                "evidence": readback,
                                "gate": verdict,
                            },
                            identity=identity,
                        )
                    ).decision
                    readback["review"] = review
                    if (
                        review.get("verdict") != "CLEAR"
                        or not isinstance(review.get("reason"), str)
                        or not review["reason"].strip()
                        or not isinstance(review.get("evidence_refs"), list)
                        or not review["evidence_refs"]
                        or any(
                            ref
                            not in {
                                "preregistration",
                                "readback",
                                "correlation",
                                "gate",
                                "probe_evidence",
                            }
                            for ref in review["evidence_refs"]
                        )
                    ):
                        verdict["status"] = "REVIEW_PENDING"
                        verdict["pending"].append("candidate_review")
                gate = {alpha_id: verdict}
                self.receipts.audit(
                    prior_dir,
                    prereg,
                    [alpha_id],
                    {alpha_id: readback},
                    gate,
                    contender_ids=[alpha_id, *other_ids],
                    audit_id=f"{Path(batch_dir).name}_{alpha_id}",
                    error_dir=batch_dir,
                )
                verdict = gate[alpha_id]
                if local_self_correlation_state(local_self, self_limit) == "fail":
                    item["local_self_rejected"] = True
                if verdict.get("ra_fail_count"):
                    item["ra_rejected"] = True
            except Exception as exc:
                # An incomplete re-audit must not leave a gateway authorization
                # or an apparently verified retained comparator behind.
                if not ra_rechecked:
                    item["retained_unverified"] = True
                    if alpha_id not in unresolved:
                        unresolved.append(alpha_id)
                    self.case_evidence.register_alpha_state(
                        alpha_id, {"state": "RA_UNAVAILABLE", "ra_fail_count": None,
                                   "ra_readable": False,
                                   "self_corr_max": self.config["gate"]["self_corr_max"]})
                if not isinstance(verdict, dict):
                    verdict = {
                        "status": "PENDING_FULL_AUDIT",
                        "failures": [],
                        "pending": [],
                    }
                verdict.setdefault("pending", []).append(
                    "retained_reaudit_unavailable:" + type(exc).__name__
                )
                if verdict.get("status") == "CANDIDATE":
                    verdict["status"] = "PENDING_FULL_AUDIT"
            item["status"] = verdict["status"]
            item["reaudit_required"] = verdict["status"] != "CANDIDATE"
            reaudits[alpha_id] = verdict
            for failure in verdict.get("failures", []):
                if failure.startswith("pairwise:"):
                    other = failure.split(":", 1)[1]
                    if other in contenders:
                        contenders[other]["status"] = "PAIRWISE_CONFLICT"
                        contenders[other]["reaudit_required"] = True
                        reaudits[other] = {
                            "status": "PAIRWISE_CONFLICT",
                            "failures": ["pairwise:" + alpha_id],
                            "pending": ["pairwise_conflict_requires_user_choice"],
                        }
            for pending in verdict.get("pending", []):
                if pending.startswith("pairwise_unavailable:"):
                    other = pending.split(":", 1)[1]
                    if (
                        other in contenders
                        and contenders[other].get("status") == "CANDIDATE"
                    ):
                        contenders[other]["status"] = "PAIRWISE_PENDING"
                        contenders[other]["reaudit_required"] = True
        atomic_write_json(Path(batch_dir) / "retained_candidate_audits.json", reaudits)
