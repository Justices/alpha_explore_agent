"""Bounded read-only history for one Super scope or immutable Alpha source."""

from alpha_research.knowledge.common import KnowledgeError


class ResearchHistoryReader:
    def __init__(self, records):
        self.records = records

    def super_findings(self, region, objective, *, exclude_run_id=None, limit=5):
        """Return bounded, same-region/objective Super outcomes as planning context."""
        if type(limit) is not int or limit < 1:
            raise KnowledgeError("Super feedback limit must be positive")
        rows = [
            row
            for row in self.records.list("super_run")
            if row.get("run_id") != exclude_run_id
            and row.get("region") == region
            and row.get("objective") == objective
        ]
        rows.sort(key=lambda row: row.get("updated_at", ""), reverse=True)
        findings = []
        for row in rows[:limit]:
            candidate = {}
            if isinstance(row.get("candidate_id"), str):
                try:
                    candidate = self.records.get("candidate", row["candidate_id"])
                except (FileNotFoundError, ValueError):
                    candidate = {}
            findings.append(
                {
                    "run_id": row["run_id"],
                    "status": row.get("status"),
                    "candidate_alpha_id": row.get("candidate_alpha_id"),
                    "candidate_status": row.get("candidate_status"),
                    "preferred_status": row.get("preferred_status"),
                    "proposal_sha256": row.get("proposal_sha256"),
                    "candidate_definition_sha256": row.get(
                        "candidate_definition_sha256"
                    ),
                    "failures": candidate.get("failures", []),
                    "pending": candidate.get("pending", []),
                    "metrics": candidate.get("metrics", {}),
                    "audit_ref": row.get("audit_ref"),
                    "readback_ref": row.get("readback_ref"),
                }
            )
        return findings

    def optimization_findings(self, source_info, *, limit=5):
        """Return bounded outcomes for the same immutable source definition only."""
        if type(limit) is not int or limit < 1:
            raise KnowledgeError("optimization feedback limit must be positive")
        source_alpha_id = source_info.get("alpha_id")
        source_digest = source_info.get("source_properties_sha256")
        if not isinstance(source_alpha_id, str) or not isinstance(source_digest, str):
            raise KnowledgeError(
                "optimization feedback requires a verified source identity"
            )
        rows = [
            row
            for row in self.records.list("candidate_branch")
            if row.get("source_alpha_id") == source_alpha_id
            and row.get("source_properties_sha256") == source_digest
        ]
        rows.sort(
            key=lambda row: (row.get("updated_at", ""), row.get("created_at", "")),
            reverse=True,
        )
        findings = []
        for row in rows[:limit]:
            candidate = {}
            if isinstance(row.get("candidate_id"), str):
                try:
                    candidate = self.records.get("candidate", row["candidate_id"])
                except (FileNotFoundError, ValueError):
                    candidate = {}
            findings.append(
                {
                    "branch_id": row["branch_id"],
                    "objective": row.get("objective"),
                    "rationale": row.get("rationale"),
                    "changes": row.get("changes", []),
                    "status": row.get("status"),
                    "candidate_status": row.get("candidate_status"),
                    "preferred_status": row.get("preferred_status"),
                    "proposal_sha256": row.get("proposal_sha256"),
                    "candidate_definition_sha256": row.get(
                        "candidate_definition_sha256"
                    ),
                    "failures": candidate.get("failures", []),
                    "pending": candidate.get("pending", []),
                    "metrics": candidate.get("metrics", {}),
                    "receipt_ref": row.get("receipt_ref"),
                    "audit_ref": row.get("audit_ref"),
                }
            )
        return findings
