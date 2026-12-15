"""Receive verified Regular feedback without controlling research execution.

A local explicit review accepts the evidence as an advisory knowledge proposal,
not a validation of causal effect or an Alpha qualification.
"""
from pathlib import Path
from typing import Protocol
from alpha_research.knowledge.intelligence_contracts import (
    EvidencePublisher, KnowledgeKey, proposal, digest_value, text_value,
)
from alpha_research.knowledge.research_feedback import FeedbackProposalStore
from alpha_research.knowledge.feedback_publication import FeedbackPublication
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.state.store import read_json
from alpha_research.workflows.regular.batch_repository import BatchRepository
from alpha_research.workflows.regular.mechanism_sharing import managed_owner, account_child_evidence
from alpha_research.workflows.regular.intelligence_feedback import regular_feedback_proposals, attempt_regular_feedback


class FeedbackCatalog(Protocol):
    def feedback_identity(self) -> dict: ...
    def verify_catalog_evidence(self, evidence) -> dict: ...
    def field_partition(self, *, region, delay, universe, dataset_id, retain=False) -> dict: ...


class RegularFeedbackReview:
    def __init__(self, tasks, catalog: FeedbackCatalog, publisher: EvidencePublisher):
        self.tasks, self.catalog = tasks, catalog
        self.publication = FeedbackPublication(publisher)

    def _source(self, task_id, batch_ref):
        row = self.tasks.load(task_id)
        owner = self.tasks.binding(task_id)
        if row.get("workflow") != "regular" or row.get("deleted_at") or owner.layout != "isolated":
            raise ValueError("feedback requires an owned Regular task")
        if not isinstance(batch_ref, str):
            raise ValueError("feedback requires a relative batch reference")
        relative = Path(batch_ref)
        if relative.is_absolute() or ".." in relative.parts or relative.as_posix() != batch_ref:
            raise ValueError("invalid feedback batch reference")
        child = owner.root / relative
        if (not child.is_relative_to(owner.root / "runs") or child.parent.name != "execution"
                or any(item.is_symlink() for item in (child, *child.parents))
                or child.resolve() != child or not owner.owns(child)
                or managed_owner(child.parent.parent) != owner):
            raise ValueError("feedback batch ownership mismatch")
        parent = BatchRepository(child.parent.parent).load_context()
        context = BatchRepository(child).load_context()
        identity = self.catalog.feedback_identity()
        if (context.field_research_version != 3 or parent.memory_account_namespace != identity["memory_account_namespace"]
                or context.memory_account_namespace != parent.memory_account_namespace):
            raise ValueError("feedback requires verified account-owned production readback")
        platform = account_child_evidence(owner, parent, child)
        return child, context, {**identity, "platform_source": platform["source_refs"]}

    def inspect(self, *, task_id, batch_ref, after=None, limit=50):
        child, _, _ = self._source(task_id, batch_ref)
        return FeedbackProposalStore(child).list(after=after, limit=limit)

    def retry(self, *, task_id, batch_ref, phase):
        if phase not in {"readback", "qualified"}:
            raise ValueError("invalid feedback retry phase")
        child, _, _ = self._source(task_id, batch_ref)
        gate = self._gate(child) if phase == "qualified" else None
        return attempt_regular_feedback(child, gate=gate)

    @staticmethod
    def _gate(child):
        path = child / "gate.json"
        if path.is_symlink():
            raise ValueError("untrusted feedback gate")
        gate = read_json(path)
        if not isinstance(gate, dict):
            raise ValueError("saved qualification unavailable")
        return gate

    def _verified_proposal(self, task_id, batch_ref, sha256):
        digest_value(sha256)
        child, context, identity = self._source(task_id, batch_ref)
        staged = FeedbackProposalStore(child).load(sha256)
        gate = self._gate(child) if "gate_ref" in staged["source"] else None
        # Re-derive from original readback, never trust a submitted proposal body.
        values = regular_feedback_proposals(child, gate=gate)
        if not any(fingerprint_json(value) == sha256 and value == staged for value in values):
            raise ValueError("feedback source changed or cannot be reproduced")
        return child, context, identity, staged

    def disposition(self, *, task_id, batch_ref, sha256, decision, review_note):
        child, _, _, staged = self._verified_proposal(task_id, batch_ref, sha256)
        return self.publication.disposition(FeedbackProposalStore(child), sha256,
            decision=decision, review_note=review_note, feedback=staged)

    def accept(self, *, task_id, batch_ref, sha256, review_note):
        text_value(review_note, 1200)
        child, context, identity, staged = self._verified_proposal(task_id, batch_ref, sha256)
        def verify(key, record):
            if (key.account_namespace != identity["catalog_account_namespace"] or key.origin != identity["origin"]
                    or key.scope != {name: context.scope[name] for name in ("region", "delay", "universe")}
                    or key.dataset_id != context.dataset_id or key.kind != staged["kind"]
                    or key.entity_id != sha256 or record["body"]["platform_source"] != identity["platform_source"]):
                raise ValueError("prepared feedback publication identity mismatch")
            if self.catalog.verify_catalog_evidence(record["evidence"])["status"] != "VERIFIED_HISTORICAL":
                raise ValueError("prepared feedback catalog evidence unavailable")
        return self.publication.accept(FeedbackProposalStore(child), sha256,
            prepare=lambda: self._prepare(context, identity, staged, task_id, batch_ref, sha256, review_note),
            verify=verify, feedback=staged, review_note=review_note)

    def _prepare(self, context, identity, staged, task_id, batch_ref, sha256, review_note):
        scope = {key: context.scope[key] for key in ("region", "delay", "universe")}
        partition = self.catalog.field_partition(**scope, dataset_id=context.dataset_id, retain=True)
        evidence = partition["evidence"]
        key = KnowledgeKey.from_evidence(evidence, staged["kind"], sha256)
        if (key.account_namespace != identity["catalog_account_namespace"] or key.origin != identity["origin"]
                or key.scope != scope or key.dataset_id != context.dataset_id
                or evidence["sha256"] != partition["snapshot_sha256"]):
            raise ValueError("feedback catalog identity mismatch")
        # Check precise definitions for referenced members, not only matching names.
        current = {row["id"]: fingerprint_json(row) for row in partition["rows"]}
        captured = {row["id"]: fingerprint_json(row) for row in context.fields}
        fields = staged["field_ids"]
        if any(field not in current or captured.get(field) != current[field] for field in fields):
            raise ValueError("feedback field definitions changed; retain as local historical proposal")
        body = {"feedback": staged, "review": {"decision": "ACCEPT_AS_ADVISORY",
                "note": review_note, "proposal_sha256": sha256, "task_id": task_id,
                "batch_ref": batch_ref}, "field_definition_sha256": {field: current[field] for field in fields},
                "platform_source": identity["platform_source"], "qualification_authority": False}
        record = proposal(key, evidence, body, "explicit-feedback-review")
        return record
