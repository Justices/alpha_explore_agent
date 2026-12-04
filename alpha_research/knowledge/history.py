"""Bounded read-only history for one Super scope or immutable Alpha source."""

from alpha_research.knowledge.common import KnowledgeError
from collections import Counter


class ResearchHistoryReader:
    def __init__(self, records, *, diagnostics):
        self.records = records
        self.diagnostics = diagnostics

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
        rows = self._optimization_rows(source_info)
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
                    "candidate_definition_sha256": row.get("candidate_definition_sha256"),
                    "failures": candidate.get("failures", []),
                    "pending": candidate.get("pending", []),
                    "metrics": candidate.get("metrics", {}),
                    "receipt_ref": row.get("receipt_ref"),
                    "audit_ref": row.get("audit_ref"),
                }
            )
        return findings

    def _optimization_rows(self, source_info):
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
        return rows

    def optimization_review(self, source_info, *, baseline_details, effective_settings,
                            limit=5, exclude_run_id=None):
        """Recent and diverse failures, with descriptive same-source comparisons.

        Full definition digests are for local deduplication, not model context.
        A difference from a saved source is not a controlled causal comparison.
        """
        if type(limit) is not int or limit < 1:
            raise KnowledgeError("optimization feedback limit must be positive")
        rows = [row for row in self._optimization_rows(source_info)
                if exclude_run_id is None or row.get("run_id") != exclude_run_id]
        baseline = self.diagnostics.metrics(baseline_details)
        findings, counts = [], Counter()
        for row in rows:
            candidate = {}
            if isinstance(row.get("candidate_id"), str):
                try:
                    candidate = self.records.get("candidate", row["candidate_id"])
                except (FileNotFoundError, ValueError):
                    candidate = {}
            verified = (candidate.get("workflow") == "optimization"
                        and candidate.get("candidate_ref") == row["branch_id"]
                        and (not row.get("candidate_alpha_id")
                             or candidate.get("alpha_id") == row["candidate_alpha_id"])
                        and (not row.get("candidate_status")
                             or candidate.get("status") == row["candidate_status"]))
            if not verified:
                candidate = {}
            metrics = self.diagnostics.metrics({"is": {
                **(candidate.get("metrics") or {}), **(candidate.get("observed_metrics") or {})}})
            diagnostic = self.diagnostics.analyze(verdict=candidate, details={"is": metrics})
            counts.update(diagnostic["categories"])
            aligned = verified and row.get("effective_settings") == effective_settings
            findings.append({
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
                    "metrics": metrics,
                    "categories": diagnostic["categories"],
                    "failure_modes": sorted({"pairwise" if failure.startswith("pairwise:") else failure
                                             for failure in diagnostic["failures"]}),
                    "primary_blocker": diagnostic["primary_blocker"],
                    "correlations": diagnostic["correlations"],
                    "evidence_state": "available" if verified else "unresolved",
                    "comparison": {
                        "status": "reported_metrics_compared" if aligned else "unresolved",
                        "metric_deltas": {key: value - baseline[key] for key, value in metrics.items()
                                          if aligned and key in baseline},
                        "descriptive_only": True,
                        "limitations": ["time_alignment_unverified", "not_a_causal_effect"],
                    },
                    "receipt_ref": row.get("receipt_ref"),
                    "audit_ref": row.get("audit_ref"),
                })
        # Preserve concrete failure modes even when they share a broad category.
        selected = findings[:min(2, limit)]
        represented = {tag for item in selected for tag in item["failure_modes"]}
        for item in findings[len(selected):]:
            if len(selected) >= limit:
                break
            if set(item["failure_modes"]) - represented:
                selected.append(item)
                represented.update(item["failure_modes"])
        for item in findings:
            if len(selected) >= limit:
                break
            if item not in selected:
                selected.append(item)
        return {"schema_version": 1, "source_alpha_id": source_info["alpha_id"],
                "source_properties_sha256": source_info["source_properties_sha256"],
                "attempt_count": len(rows), "omitted_count": len(rows) - len(selected),
                "attempt_count_basis": "saved_candidate_branches_only",
                "category_counts": dict(counts), "findings": selected,
                "definition_digests": sorted({row["candidate_definition_sha256"] for row in rows
                                               if isinstance(row.get("candidate_definition_sha256"), str)})}
