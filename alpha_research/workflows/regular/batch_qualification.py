"""Readback and ordered qualification of a completed Regular batch."""

from alpha_research.simulation.ports import PlatformCasePort

from alpha_research.workflows.regular.batch_repository import BatchRepository
from pathlib import Path
from copy import deepcopy
import hashlib
import time
from alpha_research.progress import write_pipeline_progress
from alpha_research.state.store import (
    atomic_write_json,
)
from alpha_research.qualification.gates import (
    evaluate_candidate,
    local_self_correlation_state,
    parse_correlations,
    prefilter_ra_details,
)
from alpha_research.qualification.ppa import ppa_gate_kwargs
import json
from alpha_research.workflows.regular.errors import (
    ResearchError, QualificationReadPending, network_recovery_code,
)
from alpha_research.domain.events import emit_execution_event


class RegularBatchQualification:
    """Own ordered readback, RA/local/platform checks and case reconciliation."""

    def __init__(
        self,
        *,
        gateway,
        config,
        case_evidence,
        decisions,
        retained_candidates,
        receipts,
        diagnostic_evidence,
    ):
        self.gateway = gateway
        self.config = deepcopy(config)
        self.case_evidence = case_evidence
        self.decisions = decisions
        self.retained_candidates = retained_candidates
        self.receipts = receipts
        self.diagnostic_evidence = diagnostic_evidence

    def collect_yearly_evidence(self, batch_dir, alpha_ids):
        """Read-only optional diagnostics. Never evaluate RA or alter Case state."""
        gateway = PlatformCasePort(
            self.gateway, BatchRepository(batch_dir).platform_binding()
        )
        return {alpha_id: self.diagnostic_evidence.read_yearly(gateway, alpha_id)
                for alpha_id in alpha_ids}

    def _readback(self, *, batch_dir, alpha_ids, gateway, execution_context, prefetched_yearly):
        identity = BatchRepository(batch_dir).decision_identity()
        readback = {}
        for alpha_id in alpha_ids:
            try:
                details = gateway.call("get_alpha_details", alpha_id=alpha_id)
            except Exception as exc:
                # No Case or gate mutation has occurred yet. Only an explicit
                # read-only failure is deferrable; connection loss, integrity
                # errors and unknown failures retain their original semantics.
                if network_recovery_code(exc) == "NETWORK_READ_UNAVAILABLE":
                    raise QualificationReadPending() from exc
                raise
            if not isinstance(details, dict) or details.get("id") != alpha_id:
                raise ResearchError("Alpha read-back ID mismatch; gate remains pending")
            is_data = details.get("is") if isinstance(details, dict) else None
            readback[alpha_id] = {
                "details": details,
                "yearly_stats": (
                    prefetched_yearly[alpha_id]
                    if isinstance(prefetched_yearly, dict) and alpha_id in prefetched_yearly
                    else self.diagnostic_evidence.read_yearly(gateway, alpha_id)
                ),
                "checks": {
                    "checks": (
                        is_data.get("checks") if isinstance(is_data, dict) else None
                    )
                },
            }
        readback_sha256 = hashlib.sha256(
            json.dumps(
                readback, ensure_ascii=False, sort_keys=True, separators=(",", ":")
            ).encode("utf-8")
        ).hexdigest()
        emit_execution_event(
            execution_context,
            "regular.readback_completed",
            batch_ref=str(batch_dir),
            alpha_ids=alpha_ids,
            readback_count=len(readback),
            readback_sha256=readback_sha256,
        )
        return readback, identity

    def _prepare_case(self, *, batch_dir, prereg, alpha_ids, simulation_settings, execution_context, readback):
        scope = prereg["scope"]
        simulation_settings = simulation_settings or prereg.get("simulation_settings")
        if not isinstance(simulation_settings, dict) or not simulation_settings:
            raise ResearchError(
                "verified simulation settings are required for qualification"
            )
        case_path = self.case_evidence.case_path(prereg["objective"], scope)
        case = self.case_evidence.read_case(prereg["objective"], scope)
        operator_counts = prereg.get("operator_counts") or {}
        prelim = {}
        for alpha_id, evidence in readback.items():
            expression = prereg["variants"][alpha_ids.index(alpha_id)]["expression"]
            prelim[alpha_id] = evaluate_candidate(
                evidence["details"],
                evidence["checks"],
                scope["region"],
                self.config,
                operator_count=operator_counts.get(expression),
                **ppa_gate_kwargs(prereg, expression),
            )
        emit_execution_event(
            execution_context,
            "regular.ra_gate_completed",
            batch_ref=str(batch_dir),
            results={
                alpha_id: {
                    "ra_fail_count": verdict.get("ra_fail_count"),
                    "correlation_allowed": verdict.get("correlation_allowed"),
                    "status": verdict.get("status"),
                }
                for alpha_id, verdict in prelim.items()
            },
        )
        contenders = dict(case.get("contenders") or {})
        for alpha_id, item in contenders.items():
            if alpha_id not in alpha_ids and item.get("status") == "CANDIDATE":
                item["status"] = "PENDING_FULL_AUDIT"
                item["reaudit_required"] = True
        case["contenders"] = contenders
        atomic_write_json(case_path, case)
        self_limit = self.config["gate"]["self_corr_max"]
        return scope, simulation_settings, case_path, case, operator_counts, prelim, contenders, self_limit

    def _refresh_retained(self, *, contenders, alpha_ids, scope, self_limit, batch_dir, prelim):
        retained_unverified, retained_prechecks = (
            self.retained_candidates.refresh_retained(
                contenders, alpha_ids, scope, self_limit, batch_dir
            )
        )
        self.retained_candidates.reaudit_retained(
            contenders,
            alpha_ids,
            retained_prechecks,
            scope,
            batch_dir,
            retained_unverified,
        )
        for alpha_id in alpha_ids:
            verdict = prelim[alpha_id]
            if verdict["correlation_allowed"]:
                contenders.setdefault(
                    alpha_id, {"status": "EVIDENCE_PENDING", "batch": str(batch_dir)}
                )
        return retained_unverified, contenders

    def _prefilter_local_self(self, *, gateway, alpha_ids, readback, prelim, contenders, prereg, scope, self_limit, batch_dir, operator_counts, execution_context):
        prefilters = {}
        new_unverified = []
        for alpha_id, evidence in readback.items():
            if not prelim[alpha_id]["correlation_allowed"]:
                continue
            state = {
                "state": "RA_PASSED",
                "ra_fail_count": 0,
                "ra_readable": True,
                "self_corr_max": self_limit,
            }
            self.case_evidence.register_alpha_state(alpha_id, state)
            try:
                prefilter = gateway.call(
                    "check_local_self_correlation",
                    alpha_id=alpha_id,
                    self_corr_max=self_limit,
                    batch_id=Path(batch_dir).name,
                )
            except Exception as exc:
                prefilter = {
                    "status": "pending",
                    "reason": type(exc).__name__,
                    "limit": self_limit,
                }
            prefilters[alpha_id] = prefilter
            evidence["local_self_correlation"] = prefilter
            try:
                latest = prefilter_ra_details(alpha_id, evidence["details"], prefilter)
            except Exception:
                self.case_evidence.register_alpha_state(
                    alpha_id, {"state": "RA_UNAVAILABLE", "ra_fail_count": None,
                               "ra_readable": False, "self_corr_max": self_limit})
                raise
            if isinstance(prefilter, dict) and "ra_details" in prefilter:
                evidence["previous_details"] = evidence["details"]
                evidence["details"] = latest
                latest_is = latest.get("is")
                evidence["checks"] = {
                    "checks": latest_is.get("checks")
                    if isinstance(latest_is, dict)
                    else None
                }
                expression = prereg["variants"][alpha_ids.index(alpha_id)]["expression"]
                prelim[alpha_id] = evaluate_candidate(
                    latest,
                    evidence["checks"],
                    scope["region"],
                    self.config,
                    operator_count=operator_counts.get(expression),
                    **ppa_gate_kwargs(prereg, expression),
                )
            current = prelim[alpha_id]
            if not current["correlation_allowed"]:
                failed = current["ra_fail_count"]
                state = {
                    "state": "RA_FAILED" if failed else "RA_UNAVAILABLE",
                    "ra_fail_count": failed if failed else None,
                    "ra_readable": bool(failed),
                    "self_corr_max": self_limit,
                }
                if alpha_id in contenders:
                    contenders[alpha_id]["ra_rejected"] = bool(failed)
                    contenders[alpha_id]["retained_unverified"] = not bool(failed)
                    if not failed:
                        new_unverified.append(alpha_id)
            else:
                state["local_self"] = prefilter
            self.case_evidence.register_alpha_state(alpha_id, state)
            if alpha_id in contenders:
                contenders[alpha_id]["local_self_rejected"] = (
                    local_self_correlation_state(prefilter, self_limit) == "fail"
                )
        emit_execution_event(
            execution_context,
            "regular.local_self_correlation_completed",
            batch_ref=str(batch_dir),
            results={
                alpha_id: {
                    "status": value.get("status") if isinstance(value, dict) else None,
                    "limit": value.get("limit") if isinstance(value, dict) else None,
                    "reason_sha256": (
                        hashlib.sha256(value["reason"].encode("utf-8")).hexdigest()
                        if isinstance(value, dict)
                        and isinstance(value.get("reason"), str)
                        else None
                    ),
                    "ra_details_sha256": (
                        hashlib.sha256(
                            json.dumps(
                                value["ra_details"],
                                ensure_ascii=False,
                                sort_keys=True,
                                separators=(",", ":"),
                            ).encode("utf-8")
                        ).hexdigest()
                        if isinstance(value, dict)
                        and isinstance(value.get("ra_details"), dict)
                        else None
                    ),
                }
                for alpha_id, value in prefilters.items()
            },
        )
        return prefilters, new_unverified, prelim, contenders

    def _evaluate_correlations(self, *, gateway, identity, readback, prelim, prefilters, retained_unverified, new_unverified, contenders, prereg, scope, self_limit, batch_dir, alpha_ids, operator_counts, execution_context):
        gate = {}
        for alpha_id, evidence in readback.items():
            preliminary = prelim[alpha_id]
            correlations = None
            expected = [
                other
                for other, item in contenders.items()
                if other != alpha_id
                and not item.get("local_self_rejected")
                and not item.get("ra_rejected")
                and not item.get("retained_unverified")
            ]
            prefilter = prefilters.get(alpha_id)
            if (
                preliminary["correlation_allowed"]
                and local_self_correlation_state(prefilter, self_limit) == "pass"
            ):
                raw_correlation = gateway.call(
                    "check_correlation",
                    alpha_id=alpha_id,
                    contender_ids=expected,
                    self_corr_max=self_limit,
                    batch_id=Path(batch_dir).name,
                )
                correlations = parse_correlations(raw_correlation, expected)
                evidence["correlation_raw"] = raw_correlation
            expression = prereg["variants"][alpha_ids.index(alpha_id)]["expression"]
            verdict = evaluate_candidate(
                evidence["details"],
                evidence["checks"],
                scope["region"],
                self.config,
                correlations=correlations,
                pairwise=(correlations or {}).get("pairwise"),
                expected_pairwise_ids=expected,
                operator_count=operator_counts.get(expression),
                **ppa_gate_kwargs(prereg, expression),
                local_self=(
                    (prefilter if isinstance(prefilter, dict) else {})
                    if preliminary["correlation_allowed"]
                    else None
                ),
            )
            verdict["correlations"] = correlations
            verdict["local_self_correlation"] = prefilter
            verdict["pending"].extend(
                "retained_contender_unverified:" + other
                for other in retained_unverified
            )
            verdict["pending"].extend(
                "case_contender_unverified:" + other
                for other in new_unverified
                if other != alpha_id
            )
            if (
                retained_unverified
                or any(other != alpha_id for other in new_unverified)
            ) and verdict["status"] == "CANDIDATE":
                verdict["status"] = "EVIDENCE_PENDING"
            if verdict["status"] == "CANDIDATE":
                review = (
                    _decision := self.decisions.decide(
                        "review_candidate",
                        {
                            "objective": prereg["objective"],
                            "dataset_id": prereg["dataset_id"],
                            "scope": scope,
                            "preregistration": prereg,
                            "alpha_id": alpha_id,
                            "evidence": evidence,
                            "gate": verdict,
                        },
                        identity=identity,
                    )
                ).decision
                evidence["review"] = review
                emit_execution_event(
                    execution_context,
                    "regular.candidate_review_completed",
                    batch_ref=str(batch_dir),
                    alpha_id=alpha_id,
                    verdict=review.get("verdict"),
                    evidence_refs=review.get("evidence_refs", []),
                )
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
                    verdict["status"] = (
                        review.get("verdict")
                        if review.get("verdict")
                        in {"ROBUSTNESS_REVIEW", "TRADEOFF_REVIEW"}
                        else "REVIEW_PENDING"
                    )
                    verdict["pending"].append("candidate_review")
            gate[alpha_id] = verdict
            if alpha_id in contenders:
                contenders[alpha_id]["status"] = verdict["status"]
            for failed in verdict["failures"]:
                if failed.startswith("pairwise:"):
                    other = failed.split(":", 1)[1]
                    if other in contenders:
                        contenders[other]["status"] = "PAIRWISE_CONFLICT"
            for item in verdict["pending"]:
                if item.startswith("pairwise_unavailable:"):
                    other = item.split(":", 1)[1]
                    if (
                        other in contenders
                        and contenders[other]["status"] == "CANDIDATE"
                    ):
                        contenders[other]["status"] = "PAIRWISE_PENDING"
        for alpha_id, verdict in gate.items():
            current = contenders.get(alpha_id, {}).get("status")
            if current in {"PAIRWISE_CONFLICT", "PAIRWISE_PENDING"}:
                verdict["status"] = current
        return gate, contenders

    def _persist_qualification(self, *, batch_dir, prereg, alpha_ids, readback, gate, contenders, case, execution_context, started):
        self.receipts.audit(
            batch_dir,
            prereg,
            alpha_ids,
            readback,
            gate,
            contender_ids=[
                alpha_id
                for alpha_id, item in contenders.items()
                if not item.get("local_self_rejected")
                and not item.get("ra_rejected")
                and not item.get("retained_unverified")
            ],
        )
        for alpha_id, verdict in gate.items():
            if alpha_id in contenders:
                contenders[alpha_id]["status"] = verdict["status"]
        for alpha_id, verdict in gate.items():
            for failed in verdict["failures"]:
                if failed.startswith("pairwise:"):
                    other = failed.split(":", 1)[1]
                    if other in contenders:
                        contenders[other]["status"] = "PAIRWISE_CONFLICT"
        for alpha_id, verdict in gate.items():
            if contenders.get(alpha_id, {}).get("status") == "PAIRWISE_CONFLICT":
                verdict["status"] = "PAIRWISE_CONFLICT"
        emit_execution_event(
            execution_context,
            "regular.qualification_records_persisted",
            batch_ref=str(batch_dir),
            records={
                alpha_id: {
                    "candidate_id": verdict.get("candidate_id"),
                    "candidate_status": verdict.get("status"),
                    "candidate_record_ref": verdict.get("candidate_record_ref"),
                    "preferred_record_ref": verdict.get("preferred_record_ref"),
                    "preferred_status": verdict.get("preferred_status"),
                }
                for alpha_id, verdict in gate.items()
            },
            canonical_audit_ref=next(
                (
                    verdict.get("canonical_audit", {}).get("audit_path")
                    for verdict in gate.values()
                    if isinstance(verdict.get("canonical_audit"), dict)
                    and isinstance(verdict["canonical_audit"].get("audit_path"), str)
                ),
                None,
            ),
        )
        case["contenders"] = contenders
        atomic_write_json(batch_dir / "gate.json", gate)
        emit_execution_event(
            execution_context,
            "regular.correlation_gate_completed",
            batch_ref=str(batch_dir),
            results={
                alpha_id: {
                    "status": verdict.get("status"),
                    "failures": verdict.get("failures", []),
                    "pending": verdict.get("pending", []),
                    "ra_fail_count": verdict.get("ra_fail_count"),
                }
                for alpha_id, verdict in gate.items()
            },
            gate_ref=str(batch_dir / "gate.json"),
        )
        write_pipeline_progress("Regular 资格审核记录已保存", phase="qualification_completed",
                                workflow="regular", metrics={
                                    "elapsed_ms": round((time.monotonic() - started) * 1000, 3),
                                    "expressions": len(alpha_ids),
                                    "candidate_count": sum(row.get("status") == "CANDIDATE" for row in gate.values()),
                                    "preferred_count": sum(row.get("preferred_status") == "PREFERRED" for row in gate.values()),
                                    "pending_count": sum(bool(row.get("pending")) for row in gate.values()),
                                })

    def qualify(
        self, *, batch_dir, prereg, alpha_ids, simulation_settings, execution_context,
        prefetched_yearly=None,
    ):
        started = time.monotonic()
        gateway = PlatformCasePort(
            self.gateway, BatchRepository(batch_dir).platform_binding()
        )
        readback, identity = self._readback(
            batch_dir=batch_dir, alpha_ids=alpha_ids, gateway=gateway,
            execution_context=execution_context, prefetched_yearly=prefetched_yearly,
        )
        (
            scope, simulation_settings, case_path, case, operator_counts,
            prelim, contenders, self_limit,
        ) = self._prepare_case(
            batch_dir=batch_dir, prereg=prereg, alpha_ids=alpha_ids,
            simulation_settings=simulation_settings, execution_context=execution_context,
            readback=readback,
        )
        retained_unverified, contenders = self._refresh_retained(
            contenders=contenders, alpha_ids=alpha_ids, scope=scope,
            self_limit=self_limit, batch_dir=batch_dir, prelim=prelim,
        )
        prefilters, new_unverified, prelim, contenders = self._prefilter_local_self(
            gateway=gateway, alpha_ids=alpha_ids, readback=readback, prelim=prelim,
            contenders=contenders, prereg=prereg, scope=scope, self_limit=self_limit,
            batch_dir=batch_dir, operator_counts=operator_counts,
            execution_context=execution_context,
        )
        gate, contenders = self._evaluate_correlations(
            gateway=gateway, identity=identity, readback=readback, prelim=prelim,
            prefilters=prefilters, retained_unverified=retained_unverified,
            new_unverified=new_unverified, contenders=contenders, prereg=prereg,
            scope=scope, self_limit=self_limit, batch_dir=batch_dir,
            alpha_ids=alpha_ids, operator_counts=operator_counts,
            execution_context=execution_context,
        )
        self._persist_qualification(
            batch_dir=batch_dir, prereg=prereg, alpha_ids=alpha_ids,
            readback=readback, gate=gate, contenders=contenders, case=case,
            execution_context=execution_context, started=started,
        )
        return readback, scope, simulation_settings, case_path, case, gate
