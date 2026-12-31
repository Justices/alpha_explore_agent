"""Projection and durable staging of advisory research feedback.

The caller verifies platform receipt identity first. These proposals cannot
mutate qualification, field observations or published taxonomy. Global
publication requires a separate receiving-domain review and source binding.
"""
from alpha_research.knowledge.intelligence_contracts import digest_value
from alpha_research.state.fingerprint import fingerprint_json


def reviewed_proposals(*, account_namespace, research_id, result_id, review_id, group, member_no,
                       receipt_sha256, request_sha256, readback, assessment):
    """Use the original validated member and its first qualification, including pending checks."""
    member = group["members"][member_no - 1]
    receipt = readback["members"][member_no - 1]
    gate = assessment["audit"]["gate"]
    observation = {
        "alpha_id": receipt["alpha_id"], "expression": member["payload"]["regular"],
        "field_ids": member["fields"], "metrics": receipt["metrics"], "sample": "IS",
        "qualification": "evaluated_snapshot", "qualification_status_at_record": assessment["candidate_status"],
        "qualification_evidence_sha256": assessment["evidence_sha"],
        "qualification_failures": gate["failures"], "qualification_pending": gate["pending"],
        "ra_fail_count": assessment.get("ra_fail_count"),
    }
    return proposals(
        account_namespace=account_namespace, research_id=research_id, dataset_id=group["dataset_id"],
        scope={k: group["settings"][k] for k in ("region", "delay", "universe")},
        source=dict(result_id=result_id, review_id=str(review_id), receipt_sha256=receipt_sha256,
                    request_sha256=request_sha256),
        observations=[observation], variants=[member["variant"]])


def proposals(*, account_namespace, dataset_id, scope, research_id, source, observations, variants):
    digest_value(account_namespace)
    digest_value(source["receipt_sha256"])
    digest_value(source["request_sha256"])
    by_expression = {row["expression"]: row for row in variants}
    output = []
    for row in observations:
        variant = by_expression[row["expression"]]
        relation = (variant.get("research") or {}).get("relationship_evidence") or {}
        fields = row.get("field_ids", relation.get("field_ids"))
        if not isinstance(fields, list) or not fields or any(not isinstance(value, str) or not value for value in fields):
            fields = []
        identity = {"account_namespace": account_namespace, "dataset_id": dataset_id,
                    "scope": scope, "research_id": research_id, "source": source,
                    "alpha_id": row["alpha_id"], "hypothesis_id": row.get("hypothesis_id")}
        output.append({**identity, "kind": "research_feedback", "status": "PENDING_REVIEW",
                       "evidence_kind": "OBSERVED", "expression": row["expression"],
                       "field_ids": fields, "observation": row, "causal_effect_proven": False,
                       "qualification_authority": False})
        if fields:
            output.append({**identity, "kind": "data_feedback", "status": "PENDING_REVIEW",
                           "evidence_kind": "SEMANTIC_INFERRED", "field_ids": fields,
                           "expression": row["expression"],
                           "question": "Review the field roles and mechanism against this exact experiment.",
                           "limitations": ["Expression-level IS results do not establish raw field properties or causality."],
                           "qualification_authority": False})
    return output


class FeedbackProposalStore:
    def __init__(self, journal, batch_id):
        self.journal = journal
        self.batch_id = batch_id

    def list(self, *, limit=50, after=None):
        if type(limit) is not int or not 1 <= limit <= 50:
            raise ValueError("invalid feedback page size")
        if after is not None:
            digest_value(after)
        rows = self.journal.feedback(self.batch_id, after, limit + 1)
        for row in rows:
            if fingerprint_json(row["proposal"]) != row["sha256"]:
                raise ValueError("feedback evidence changed")
        return {"items": rows[:limit], "next_cursor": rows[limit-1]["sha256"] if len(rows) > limit else None}

    def original(self, task_id, digest):
        digest_value(digest)
        row = self.journal.feedback_original(task_id, self.batch_id, digest)
        if row is None or fingerprint_json(row) != digest:
            raise ValueError("Feedback source or digest changed")
        return row

    def save_review(self, digest, record):
        digest_value(digest)
        if record.get("proposal_sha256") != digest or record.get("status") == "PENDING_REVIEW":
            raise ValueError("review and proposal do not match")
        return self.journal.record_feedback(self.batch_id, digest, record)

    def retain(self, proposal):
        if proposal.get("status") != "PENDING_REVIEW":
            raise ValueError("new feedback requires independent review")
        digest = fingerprint_json(proposal)
        self.journal.record_feedback(self.batch_id, digest, proposal)
        return digest
