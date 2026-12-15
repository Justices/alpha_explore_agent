"""Check retained feedback source references before optional consumption."""
from pathlib import Path
from alpha_research.state.store import file_sha256
from alpha_research.state.fingerprint import fingerprint_json


class ReviewedFeedbackEvidence:
    def __init__(self, tasks):
        self.tasks = tasks

    def verify(self, body):
        try:
            review, value = body["review"], body["feedback"]
            if review["proposal_sha256"] != fingerprint_json(value):
                return False
            row = self.tasks.load(review["task_id"])
            owner = self.tasks.binding(review["task_id"])
            if row.get("deleted_at") or owner.layout != "isolated":
                return False
            source = value["source"]
            refs = list((source.get("platform") or body["platform_source"]).values())
            if not refs:
                return False
            for name in ("receipt", "prereg", "gate", "candidate_record", "preferred_record", "source_snapshot"):
                if name + "_ref" in source:
                    refs.append({"ref": source[name + "_ref"], "sha256": source[name + "_sha256"]})
            for ref in refs:
                path = Path(ref["ref"])
                if (not path.is_absolute() or not path.is_relative_to(owner.root)
                        or path.resolve() != path or not owner.owns(path)
                        or any(p.is_symlink() for p in (path, *path.parents))
                        or file_sha256(path) != ref["sha256"]):
                    return False
            if "campaign_owner" in value:
                # Mutable Campaign review may advance to complete; verify the
                # original selection again, not the whole mutable file hash.
                from alpha_research.workflows.native_feedback import native_feedback_proposal
                from alpha_research.state.runs import RunRepository
                from alpha_research.state.records import ResearchRecordStore
                reproduced = native_feedback_proposal(RunRepository(ResearchRecordStore(owner.root)),
                    Path(source["intent_ref"]), expected_account=value["account_namespace"])
                if reproduced.get("campaign_owner") != value["campaign_owner"]:
                    return False
            return True
        except (OSError, RuntimeError, ValueError, KeyError, TypeError):
            return False
