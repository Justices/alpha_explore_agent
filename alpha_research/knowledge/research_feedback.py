"""Projection and durable staging of advisory research feedback.

The caller verifies platform receipt identity first. These proposals cannot
mutate qualification, field observations or published taxonomy. Global
publication requires a separate receiving-domain review and source binding.
"""
from pathlib import Path
from alpha_research.knowledge.intelligence_contracts import digest_value
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.sealed import is_sealed_state, write_sealed_json
from alpha_research.state.store import read_json
from alpha_research.state.writer_lock import SingleWriterLock


def proposals(*, account_namespace, dataset_id, scope, research_id, source, observations, variants):
    digest_value(account_namespace)
    digest_value(source["receipt_sha256"])
    digest_value(source["request_sha256"])
    by_expression = {row["expression"]: row for row in variants}
    output = []
    for row in observations:
        variant = by_expression[row["expression"]]
        relation = (variant.get("research") or {}).get("relationship_evidence") or {}
        fields = relation.get("field_ids")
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
    def __init__(self, batch):
        self.root = Path(batch) / "intelligence_feedback"

    def safe_path(self, name):
        if Path(name).name != name:
            raise ValueError("invalid feedback file")
        path = self.root / name
        if any(item.is_symlink() for item in (path, *path.parents)):
            raise ValueError("untrusted feedback path")
        return path

    def load(self, digest):
        path = self.safe_path(digest_value(digest) + ".json")
        record = read_json(path)
        if (not is_sealed_state(record) or record.get("schema_version") != 1
                or record.get("sha256") != digest or fingerprint_json(record.get("proposal")) != digest):
            raise ValueError("invalid feedback proposal")
        return record["proposal"]

    def list(self, *, limit=50, after=None):
        if type(limit) is not int or not 1 <= limit <= 50:
            raise ValueError("invalid feedback page size")
        if after is not None:
            digest_value(after)
        directory = self.safe_path("placeholder").parent
        names = sorted(path.stem for path in directory.glob("*.json")
                       if len(path.stem) == 64 and all(c in "0123456789abcdef" for c in path.stem)
                       and (after is None or path.stem > after))
        items = []
        for digest in names[:limit]:
            review = self.review(digest)
            items.append({"sha256": digest, "proposal": self.load(digest),
                          "publication": ({"status": review["status"], "receipt": review.get("receipt"),
                                           "reason": review.get("reason"),
                                           "review_note": (review["record"].get("note") or
                                                           review["record"].get("body", {}).get("review", {}).get("note")),
                                           "decision": review["record"].get("decision") or review["record"].get("body", {}).get("review", {}).get("decision")} if review else {"status": "PENDING_REVIEW"})})
        retries = {}
        for phase in ("readback", "qualified", "analysis", "data"):
            record = read_json(self.safe_path("retry-" + phase + ".json"))
            if record is not None:
                if not is_sealed_state(record) or record.get("phase") != phase or record.get("schema_version") != 1:
                    raise ValueError("invalid feedback retry receipt")
                retries[phase] = record
        return {"items": items, "retry": retries,
                "next_cursor": names[limit - 1] if len(names) > limit else None}

    def review(self, digest):
        path = self.safe_path("review-" + digest_value(digest) + ".json")
        if not path.exists():
            return None
        record = read_json(path)
        if (not is_sealed_state(record) or record.get("schema_version") != 1
                or record.get("proposal_sha256") != digest
                or fingerprint_json(record.get("record")) != record.get("record_sha256")):
            raise ValueError("feedback review intent damaged")
        return record

    def save_review(self, digest, record):
        path = self.safe_path("review-" + digest_value(digest) + ".json")
        previous = self.review(digest)
        if previous is not None and previous["record_sha256"] != record["record_sha256"]:
            # Only a deferred review may be superseded; preserve its exact
            # decision before advancing the current pointer. Caller holds review lock.
            if previous["status"] != "NEEDS_EVIDENCE":
                raise ValueError("feedback review decision is immutable")
            archived = self.safe_path("decision-" + digest + "-" + previous["record_sha256"] + ".json")
            if archived.exists():
                if read_json(archived) != previous:
                    raise ValueError("feedback review history damaged")
            else:
                write_sealed_json(archived, previous)
        write_sealed_json(path, record)

    def retain(self, proposal):
        digest = fingerprint_json(proposal)
        path = self.safe_path(digest + ".json")
        with SingleWriterLock(self.root / ".publish.lock"):
            if path.exists():
                old = read_json(path)
                if not is_sealed_state(old) or old.get("proposal") != proposal or old.get("sha256") != digest:
                    raise ValueError("staged feedback differs from original")
            else:
                write_sealed_json(path, {"schema_version": 1, "sha256": digest, "proposal": proposal})
        return digest
