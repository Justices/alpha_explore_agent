"""Explicit review of native scope-bound readback; no invented Dataset identity."""
from pathlib import Path
from alpha_research.knowledge.intelligence_contracts import KnowledgeKey, proposal, text_value, digest_value
from alpha_research.knowledge.feedback_publication import FeedbackPublication
from alpha_research.state.runs import RunRepository
from alpha_research.state.records import ResearchRecordStore
from alpha_research.state.fingerprint import fingerprint_json
from alpha_research.workflows.native_feedback import (native_feedback_proposal, native_store, attempt_native_feedback, NATIVE_FEEDBACK_PHASES)


class NativeFeedbackReview:
    def __init__(self, tasks, catalog, publisher):
        self.tasks, self.catalog = tasks, catalog
        self.publication = FeedbackPublication(publisher)

    def _source(self, task_id, batch_ref):
        task = self.tasks.load(task_id)
        owner = self.tasks.binding(task_id)
        if task.get("workflow") not in {"regular", "super", "optimization"} or task.get("deleted_at") or owner.layout != "isolated":
            raise ValueError("native feedback requires an owned native task")
        if not isinstance(batch_ref, str):
            raise ValueError("native feedback requires a relative intent reference")
        relative = Path(batch_ref)
        path = owner.root / relative
        if (relative.is_absolute() or ".." in relative.parts or relative.as_posix() != batch_ref
                or not path.is_relative_to(owner.root / "state/research_v1_1")
                or not path.name.endswith("_simulation_intent.json")
                or not owner.owns(path) or path.resolve() != path
                or any(item.is_symlink() for item in (path, *path.parents))):
            raise ValueError("native feedback intent ownership mismatch")
        runs = RunRepository(ResearchRecordStore(owner.root))
        identity = self.catalog.feedback_identity()
        value = native_feedback_proposal(runs, path, expected_account=identity["memory_account_namespace"])
        return runs, path, identity, value

    def inspect(self, *, task_id, batch_ref, after=None, limit=50):
        _, path, _, _ = self._source(task_id, batch_ref)
        return native_store(path).list(after=after, limit=limit)

    def retry(self, *, task_id, batch_ref, phase):
        if phase not in NATIVE_FEEDBACK_PHASES:
            raise ValueError("invalid native feedback phase")
        runs, path, identity, _ = self._source(task_id, batch_ref)
        return attempt_native_feedback(runs, path, expected_account=identity["memory_account_namespace"], phase=phase)

    def _verified_proposal(self, task_id, batch_ref, sha256):
        digest_value(sha256)
        runs, path, identity, value = self._source(task_id, batch_ref)
        staged = native_store(path).load(sha256)
        phase = staged.get("source", {}).get("phase", "readback")
        if phase != "readback":
            value = native_feedback_proposal(runs, path, expected_account=identity["memory_account_namespace"], phase=phase)
        if fingerprint_json(value) != sha256 or staged != value:
            raise ValueError("native feedback cannot be reproduced")
        return path, identity, value

    def disposition(self, *, task_id, batch_ref, sha256, decision, review_note):
        path, _, value = self._verified_proposal(task_id, batch_ref, sha256)
        return self.publication.disposition(native_store(path), sha256,
            decision=decision, review_note=review_note, feedback=value)

    def accept(self, *, task_id, batch_ref, sha256, review_note):
        text_value(review_note, 1200)
        path, identity, value = self._verified_proposal(task_id, batch_ref, sha256)
        if value["kind"] == "data_feedback":
            return self._accept_data(path, identity, value, task_id, batch_ref, sha256, review_note)
        evidence = {"kind": "native_readback", "scope": value["scope"],
                    "account_namespace": identity["catalog_account_namespace"], "origin": identity["origin"],
                    "sha256": value["source"]["receipt_sha256"], "retained": True,
                    "observed_at": value["observed_at"]}
        key = KnowledgeKey.from_evidence(evidence, "native_research_feedback", sha256)
        body = {"feedback": value, "review": {"decision": "ACCEPT_AS_ADVISORY", "note": review_note,
                "proposal_sha256": sha256, "task_id": task_id, "batch_ref": batch_ref},
                "qualification_authority": False}
        record = proposal(key, evidence, body, "explicit-feedback-review")
        def verify(previous_key, previous_record):
            if previous_key != key or previous_record != record:
                raise ValueError("native feedback review evidence changed")
        return self.publication.accept(native_store(path), sha256, prepare=lambda: record,
                                       verify=verify, feedback=value, review_note=review_note)

    def _accept_data(self, path, identity, value, task_id, batch_ref, sha256, review_note):
        owner = self.tasks.binding(task_id)
        run_id = value["run_id"]
        run_root = owner.root / "state/platform/cases" / run_id / "sessions" / run_id

        def prepare():
            partition = self.catalog.historical_field_partition(run_root, **value["scope"], dataset_id=value["dataset_id"])
            evidence = partition["evidence"]
            key = KnowledgeKey.from_evidence(evidence, "data_feedback", sha256)
            if (key.account_namespace != identity["catalog_account_namespace"] or key.origin != identity["origin"]
                    or key.scope != value["scope"] or key.dataset_id != value["dataset_id"]):
                raise ValueError("native data feedback catalog identity mismatch")
            fields = value["field_ids"]
            rows = {row["id"]: row for row in partition["rows"]}
            if not fields or any(field not in rows for field in fields):
                raise ValueError("candidate field is absent from pinned Dataset")
            for field in fields:
                row = rows[field]
                dataset = row.get("dataset")
                if (dataset.get("id") if isinstance(dataset, dict) else dataset) != key.dataset_id:
                    raise ValueError("candidate field belongs to another Dataset")
            return proposal(key, evidence, {"feedback": value, "review": {
                "decision": "ACCEPT_AS_ADVISORY", "note": review_note, "proposal_sha256": sha256,
                "task_id": task_id, "batch_ref": batch_ref},
                "field_definition_sha256": {field: fingerprint_json(rows[field]) for field in fields},
                "qualification_authority": False}, "explicit-feedback-review")

        def verify(key, record):
            current = prepare()
            if current != record or KnowledgeKey(**current["key"]) != key:
                raise ValueError("native data feedback pinned evidence changed")

        return self.publication.accept(native_store(path), sha256, prepare=prepare, verify=verify,
                                       feedback=value, review_note=review_note)
