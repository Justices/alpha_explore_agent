"""Read published evaluation evidence through its bounded repository."""

from pathlib import Path
from alpha_research.state.json_contract import read_strict_object
from alpha_research.state.records import validate_record
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.qualification.contracts import UNRESOLVED_STATUSES


class EvaluationEvidenceReader:
    def __init__(self, repository, pool, policy_sha256):
        self.repository = repository
        self.pool = pool
        self.policy_sha256 = policy_sha256

    def references(self, binding):
        for row in self.repository.list("candidate"):
            if binding.includes_record(row):
                yield self.repository.path_for("candidate", row["candidate_id"])

    def read(self, reference):
        path = Path(reference).absolute()
        if any(item.is_symlink() for item in (path, *path.parents)):
            raise ValueError("evaluation evidence path is symlinked")
        row = read_strict_object(path, "Candidate evaluation")
        validate_record("candidate", row)
        expected = self.repository.path_for("candidate", row["candidate_id"])
        if path.resolve() != expected.resolve():
            raise ValueError("evaluation reference differs from its repository")
        return row

    def settlement(self, reference):
        row = self.read(reference)
        if row.get("status") == "EVALUATION_PENDING":
            return None
        companion = self.repository.get("preferred", row["candidate_id"])
        if any(
            row.get(key) != companion.get(key)
            for key in (
                "candidate_id",
                "alpha_id",
                "workflow",
                "candidate_ref",
                "source_ref",
                "evidence_sha256",
                "policy_sha256",
            )
        ):
            return None
        if row.get("preferred_status") != companion["status"]:
            return None
        if not self.pool.publication_verified(self.policy_sha256):
            return None
        return fingerprint_json(row)

    def research_pending(self, reference):
        row = self.read(reference)
        companion = self.repository.get("preferred", row["candidate_id"])
        return (
            bool(row.get("pending"))
            or row["status"] in UNRESOLVED_STATUSES
            or bool(companion.get("pending"))
            or companion["status"] in UNRESOLVED_STATUSES
        )
