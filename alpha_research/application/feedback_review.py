"""Review retained research suggestions without granting Alpha qualification."""

from alpha_research.domain.inline_secrets import refuse_inline_secrets
from alpha_research.knowledge.intelligence_contracts import KnowledgeKey, proposal, text_value
from alpha_research.state.fingerprint import fingerprint_json


class FeedbackReview:
    def __init__(self, store, regular):
        self._store = store
        self._regular = regular

    def inbox(self, cursor=None, limit=10):
        if type(limit) is not int or not 1 <= limit <= 50 or (cursor is not None and not isinstance(cursor, dict)):
            raise ValueError("Invalid feedback page")
        source = cursor.get("source") if cursor else None
        if cursor and (source not in ("native", "regular") or not cursor.get("proposal_cursor")):
            raise ValueError("Invalid feedback cursor")
        rows = self._store.feedback(source, cursor["proposal_cursor"] if cursor else None, limit + 1)
        items = []
        for row in rows[:limit]:
            value = row["observation"]
            digest = fingerprint_json(value)
            if row["source"] == "regular" and row["digest"] != digest:
                raise ValueError("Feedback digest changed")
            publication = dict(status=row["status"], review_note=row["review_note"])
            if row["source"] == "regular":
                publication["can_publish"] = bool(
                    row["status"] in ("PENDING_REVIEW", "NEEDS_EVIDENCE")
                    and value.get("kind") in ("research_feedback", "data_feedback") and value.get("field_ids"))
            items.append(dict(source=row["source"], task_id=row["task_id"], workflow=row["workflow"], batch_ref=row["batch_id"],
                              result_id=row["id"] if row["source"] == "native" else None,
                              items=[dict(sha256=digest, proposal=value, publication=publication)]))
        next_page = None
        if len(rows) > limit:
            last = rows[limit-1]
            next_page = dict(task_id=last["task_id"], batch_ref=last["batch_id"], source=last["source"], proposal_cursor=last["id"])
        return {"items": items, "next_cursor": next_page}

    def advisory_proposal(self, result_id):
        value = self._store.observation(result_id)
        refuse_inline_secrets(value)
        return {"observation": value, "proposal_sha256": fingerprint_json(value)}

    def preview(self, request):
        if not all(isinstance(request.get(k), str) and request[k].strip() for k in ("task_id", "batch_ref", "sha256")):
            raise ValueError("反馈需要原任务、批次和摘要")
        source = request.get("source", "native")
        if source == "regular":
            if request.get("result_id"):
                raise ValueError("Regular 反馈仅接受批次与提案摘要")
            original = self._regular(request["batch_ref"]).original(request["task_id"], request["sha256"])
            return {"observation": original, "proposal_sha256": request["sha256"]}
        if source != "native" or not request.get("result_id"):
            raise ValueError("原生反馈需要结果号和有效来源")
        draft = self.advisory_proposal(request["result_id"])
        value = draft["observation"]
        if (draft["proposal_sha256"] != request["sha256"] or
                (value["task_id"], value["batch_id"]) != (request["task_id"], request["batch_ref"])):
            raise ValueError("反馈归属不匹配")
        return draft

    def _regular_decision(self, request, status):
        digest = request["sha256"]
        return self._regular(request["batch_ref"]).save_review(digest, {
            "proposal_sha256": digest, "status": status, "reviewer": "workbench",
            "reason": text_value(request.get("review_note"), 1200)})

    def disposition(self, request):
        draft = self.preview(request)
        decision = request.get("decision")
        if decision not in ("NEEDS_EVIDENCE", "REJECTED"):
            raise ValueError("Invalid feedback decision")
        if request.get("source") == "regular":
            return self._regular_decision(request, decision)
        text_value(request.get("review_note"), 1200)
        return self._store.disposition(request["result_id"], {
            "decision": decision, "review_note": request["review_note"],
            "receipt": draft["observation"]["receipt_sha256"]})

    def accept(self, request):
        """Record explicit historical feedback. Never grant qualification or execution."""
        draft = self.preview(request)
        if request.get("action") == "publish":
            if request.get("source") != "regular" or not draft["observation"].get("field_ids"):
                raise ValueError("发布需要原 Regular 批次与已核实的字段")
            return self._regular_decision(request, "PUBLISHED")
        if request.get("source") == "regular":
            return self._regular_decision(request, "ACCEPTED")
        review_note = request.get("review_note")
        text_value(review_note, 1200)
        result_id, expected_sha = request["result_id"], draft["proposal_sha256"]
        if request.get("proposal_sha256", expected_sha) != expected_sha:
            raise ValueError("Historical observation changed")
        value = draft["observation"]
        evidence = {"kind": "native_readback", "scope": value["scope"], "sha256": value["receipt_sha256"],
                    "account_namespace": value["account_namespace"], "origin": value["origin"],
                    "observed_at": value["observed_at"], "retained": True}
        key = KnowledgeKey.from_evidence(evidence, "native_research_feedback", expected_sha)
        review = {"decision": "ACCEPT_AS_ADVISORY", "note": review_note, "proposal_sha256": expected_sha,
                  "task_id": value["task_id"], "batch_ref": value["batch_id"]}
        record = proposal(key, evidence, {"feedback": value, "review": review, "qualification_authority": False},
                          "explicit-feedback-review")
        record.update(status="HISTORICAL", evidence_kind="OBSERVED")
        return self._store.publish_advisory(result_id, record, fingerprint_json(key.payload()))
