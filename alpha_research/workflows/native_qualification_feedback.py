"""Read-only native qualification projection, separate from immutable readback.

Use the already published Candidate/Preferred records, not a fresh evaluation.
A historical snapshot has no authority to qualify an Alpha again.
"""
from alpha_research.state.store import file_sha256
from alpha_research.knowledge.intelligence_contracts import digest_value


def qualification_projection(runs, aggregate, *, workflow, alpha_id, intent_ref, readback_ref):
    execution = aggregate.execution
    if execution.status != "candidate_evaluated" or not execution.candidate_id:
        raise ValueError("native qualification not settled")
    candidate_path = runs.evidence_path(execution.candidate_record_ref)
    preferred_path = runs.evidence_path(execution.preferred_record_ref)
    refs = {"candidate_record_ref": str(candidate_path), "candidate_record_sha256": file_sha256(candidate_path),
            "preferred_record_ref": str(preferred_path), "preferred_record_sha256": file_sha256(preferred_path)}
    candidate, preferred = runs.read_evidence(candidate_path), runs.read_evidence(preferred_path)
    expected_ref = aggregate.run_id if workflow == "super" else aggregate.branch_id
    identity = {"workflow": workflow, "alpha_id": alpha_id, "candidate_id": execution.candidate_id,
                "candidate_ref": expected_ref, "policy_sha256": execution.policy_sha256}
    digest_value(execution.policy_sha256)
    digest_value(candidate["evidence_sha256"])
    for row in (candidate, preferred):
        if (any(row.get(key) != value for key, value in identity.items())
                or row.get("evidence_sha256") != candidate["evidence_sha256"]
                or row.get("evidence_origin") == "OFFLINE_DOMAIN_MOCK"):
            raise ValueError("native qualification identity mismatch")
        evidence = row["evidence_refs"]
        if evidence.get("simulation_intent") != str(intent_ref) or evidence.get("readback") != str(readback_ref):
            raise ValueError("native qualification evidence lineage mismatch")
    if (candidate["status"] != execution.candidate_status or candidate["status"] == "EVALUATION_PENDING"
            or preferred["status"] != execution.preferred_status
            or candidate["preferred_status"] != preferred["status"]
            or preferred["evidence_refs"].get("candidate_record") != str(candidate_path)
            or candidate["source_ref"] != preferred["source_ref"]
            or file_sha256(candidate_path) != refs["candidate_record_sha256"]
            or file_sha256(preferred_path) != refs["preferred_record_sha256"]):
        raise ValueError("native qualification revision mismatch")

    def codes(row, name):
        values = row[name]
        if not isinstance(values, list) or any(not isinstance(x, str) for x in values):
            raise ValueError("native qualification reason codes invalid")
        return values[:32]

    gate = candidate["gate_evidence"]
    if gate.get("status") != candidate["status"] or gate.get("failures") != candidate["failures"] or gate.get("pending") != candidate["pending"]:
        raise ValueError("native qualification gate mismatch")
    return {"qualification": "evaluated_snapshot", "candidate_status_at_record": candidate["status"],
            "preferred_status_at_record": preferred["status"], "candidate_failures": codes(candidate, "failures"),
            "candidate_pending": codes(candidate, "pending"), "preferred_failures": codes(preferred, "failures"),
            "preferred_pending": codes(preferred, "pending"), "policy_sha256": execution.policy_sha256,
            "evidence_sha256": candidate["evidence_sha256"],
            "ra_fail_count": gate.get("ra_fail_count"), "correlation_allowed": gate.get("correlation_allowed"),
            "qualification_authority": False, "observed_at": candidate["updated_at"]}, refs
