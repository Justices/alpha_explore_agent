from alpha_research.qualification.contracts import QualificationEvidence

"""Verify canonical Regular receipts and reconcile the shared qualification result."""
import json
from copy import deepcopy
from datetime import datetime
from pathlib import Path

from alpha_research.config import DEFAULT_CONFIG
from alpha_research.qualification.audit_policy import reconcile_audit_evidence
from alpha_research.state.store import atomic_write_json
from alpha_research.workflows.regular.errors import ResearchError


class ReceiptVerifier:
    """Own canonical receipt binding; publication belongs to qualification."""

    def __init__(self, *, gateway, config, qualification):
        self.gateway = gateway
        self.config = deepcopy(config)
        self.qualification = qualification

    def audit(
        self,
        batch_dir,
        prereg,
        alpha_ids,
        readback,
        gate,
        contender_ids=None,
        *,
        audit_id=None,
        error_dir=None,
    ):
        raw_path = Path(batch_dir) / "simulation_raw.json"
        try:
            runner = json.loads(raw_path.read_text(encoding="utf-8")).get("runner")
            if not isinstance(runner, dict):
                raise ResearchError("canonical runner evidence is missing")
            results_path = Path(runner["output"]).resolve()
            receipt_path = results_path.with_suffix(".admission.json")
            receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
            variants = receipt.get("variants")
            if not isinstance(variants, list):
                raise ResearchError("canonical admission receipt has no variants")
            entries = {}
            for index, alpha_id in enumerate(alpha_ids):
                expression = prereg["variants"][index]["expression"]
                matches = [
                    row
                    for row in variants
                    if isinstance(row, dict) and row.get("expression") == expression
                ]
                if len(matches) != 1:
                    raise ResearchError(
                        "canonical receipt variant does not bind uniquely"
                    )
                review = readback[alpha_id].get("review") or {}
                review_reason = review.get("reason")
                if not isinstance(review_reason, str) or not review_reason.strip():
                    review_reason = "No completed model review evidence was recorded."
                review_clear = (
                    review.get("verdict") == "CLEAR"
                    and isinstance(review.get("evidence_refs"), list)
                    and bool(review["evidence_refs"])
                )
                review_status = "clear" if review_clear else "pending"
                reviews = {
                    "robustness": {"status": review_status, "evidence": review_reason},
                    "tradeoff": {"status": review_status, "evidence": review_reason},
                }
                entries[alpha_id] = {
                    "dataset": prereg["dataset_id"],
                    "subtype": "REGULAR",
                    "receipt": str(receipt_path),
                    "results": str(results_path),
                    "variant": matches[0].get("name"),
                    "field_cache_root": runner.get("field_cache_root"),
                    "reviews": reviews,
                }
            params = {
                "case_key": runner["case_key"],
                "run_id": runner["run_id"],
                "batch_id": Path(batch_dir).name,
                "alpha_ids": alpha_ids,
                "entries": entries,
                "self_corr_max": self.config["gate"]["self_corr_max"],
                "contender_ids": contender_ids
                if contender_ids is not None
                else alpha_ids,
            }
            if audit_id is not None:
                params["audit_id"] = audit_id
            audited = self.gateway.call("audit_alphas", **params)
            rows = audited.get("results") if isinstance(audited, dict) else None
            audit_path = (
                audited.get("audit_path") if isinstance(audited, dict) else None
            )
            if not isinstance(rows, list) or any(
                not isinstance(row, dict)
                or not isinstance(row.get("alpha_id"), str)
                or not row["alpha_id"]
                for row in rows
            ):
                raise ResearchError("canonical audit rows are malformed")
            by_id, duplicates = {}, set()
            for row in rows:
                alpha_id = row["alpha_id"]
                if alpha_id in by_id:
                    duplicates.add(alpha_id)
                else:
                    by_id[alpha_id] = row
            for alpha_id in duplicates:
                by_id.pop(alpha_id, None)
        except Exception as exc:
            error_path = (
                Path(error_dir) / f"{audit_id}_error.json"
                if error_dir is not None and audit_id is not None
                else Path(batch_dir) / "canonical_audit_error.json"
            )
            atomic_write_json(
                error_path,
                {
                    "status": "UNAVAILABLE",
                    "error_type": type(exc).__name__,
                    "reason": str(exc)[:2000],
                    "at": datetime.now().astimezone().isoformat(),
                },
            )
            by_id = {}
            audit_path = None

        for alpha_id, verdict in gate.items():
            result = by_id.get(alpha_id)
            if not isinstance(result, dict):
                verdict.setdefault("pending", []).append("canonical_audit_unavailable")
                verdict["pending"] = sorted(set(verdict["pending"]))
                if verdict.get("status") == "CANDIDATE":
                    verdict["status"] = "PENDING_FULL_AUDIT"
                verdict["canonical_audit"] = {
                    "status": "unavailable",
                    "audit_path": audit_path,
                }
                continue
            audit_summary = {
                "candidate_eligible": result.get("candidate_eligible"),
                "evidence_complete": result.get("evidence_complete"),
                "candidate_status": result.get("candidate_status"),
                "risk_neutralized_state": result.get("risk_neutralized_state"),
                "gate_failures": result.get("gate_failures", []),
                "gate_pending": result.get("gate_pending", []),
                "audit_path": audit_path,
            }
            configured_gate = self.config.get("gate")
            effective_gate = (
                dict(configured_gate) if isinstance(configured_gate, dict) else {}
            )
            for key in ("risk_neutralized_sharpe_min", "risk_neutralized_fitness_min"):
                effective_gate.setdefault(key, DEFAULT_CONFIG["gate"][key])
            audit_summary["gate_config"] = effective_gate
            verdict["canonical_audit"] = audit_summary
            try:
                expression = prereg["variants"][alpha_ids.index(alpha_id)]["expression"]
                reconciled = reconcile_audit_evidence(
                    alpha_id,
                    result,
                    verdict,
                    readback.get(alpha_id) or {},
                    prereg,
                    self.config,
                    expression,
                )
            except (KeyError, TypeError, ValueError, IndexError, AttributeError) as exc:
                reconciled = {
                    "failures": [],
                    "pending": [
                        f"canonical_audit:reconciliation_unavailable:{type(exc).__name__}"
                    ],
                }
            audit_summary["local_gate"] = reconciled.get("local_gate")
            audit_summary["local_correlations"] = reconciled.get("correlations")
            if (
                isinstance(reconciled.get("local_gate"), dict)
                and "ppa_eligibility" in reconciled["local_gate"]
            ):
                verdict["ppa_eligibility"] = reconciled["local_gate"]["ppa_eligibility"]
            verdict["failures"] = sorted(
                set(verdict.get("failures", []) + reconciled.get("failures", []))
            )
            verdict["pending"] = sorted(
                set(verdict.get("pending", []) + reconciled.get("pending", []))
            )
            if any(item.startswith("pairwise:") for item in verdict["failures"]):
                verdict["status"] = "PAIRWISE_CONFLICT"
            elif any(item.startswith("ra:") for item in verdict["failures"]):
                verdict["status"] = "RA_FAILED"
            elif any(
                item.startswith("platform_check:") for item in verdict["failures"]
            ):
                verdict["status"] = "PLATFORM_CHECK_FAILED"
            elif any(item.endswith("_correlation") for item in verdict["failures"]):
                verdict["status"] = "CORR_REJECTED"
            elif verdict["failures"] and verdict.get("status") == "CANDIDATE":
                verdict["status"] = "METRICS_FAILED"
            elif verdict["pending"] and verdict.get("status") == "CANDIDATE":
                verdict["status"] = "PENDING_FULL_AUDIT"
            # Preferred is strictly downstream of a fully reconciled Candidate.
            # It cannot promote a pending/failed Alpha or alter Candidate status.
            try:
                qualification = self.qualification.qualify(
                    QualificationEvidence.collect(
                        workflow="regular",
                        alpha_id=alpha_id,
                        candidate_ref=str(batch_dir),
                        source_ref=str(audit_path or batch_dir),
                        details=result.get("raw_details"),
                        correlations=reconciled.get("correlations"),
                        pairwise=(reconciled.get("correlations") or {}).get(
                            "pairwise", {}
                        ),
                        expected_pairwise_ids=list(
                            (
                                (reconciled.get("correlations") or {}).get("pairwise")
                                or {}
                            ).keys()
                        ),
                        evidence_refs={
                            "canonical_audit": str(audit_path or ""),
                            "batch_dir": str(batch_dir),
                            "local_self_correlation": result.get(
                                "local_self_correlation"
                            ),
                        },
                        external_failures=verdict.get("failures", []),
                        external_pending=verdict.get("pending", []),
                        external_status=verdict.get("status"),
                    )
                ).to_record()
                verdict["status"] = qualification["candidate_status"]
                verdict["candidate_id"] = qualification["candidate_id"]
                verdict["candidate_record_ref"] = qualification["candidate_ref"]
                verdict["preferred_record_ref"] = qualification["preferred_ref"]
                verdict["preferred"] = qualification["preferred"]
                verdict["preferred_status"] = qualification["preferred"]["status"]
            except (KeyError, TypeError, ValueError, AttributeError) as exc:
                verdict.setdefault("pending", []).append(
                    "candidate_pool_persistence_unavailable:" + type(exc).__name__
                )
                verdict["pending"] = sorted(set(verdict["pending"]))
                if verdict.get("status") == "CANDIDATE":
                    verdict["status"] = "PENDING_FULL_AUDIT"
        return by_id
