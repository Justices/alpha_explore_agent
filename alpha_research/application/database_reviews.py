"""Evaluate collected, account-bound evidence through the existing two policy owners."""

from alpha_research.domain.optimization import source_properties_digest
from alpha_research.domain.policy import ResearchPolicySnapshot
from alpha_research.knowledge.research_feedback import proposals
from alpha_research.knowledge.intelligence_contracts import KnowledgeKey, proposal, text_value
from alpha_research.domain.inline_secrets import refuse_inline_secrets
from alpha_research.qualification.contracts import UNRESOLVED_STATUSES
from alpha_research.qualification.gates import ra_correlation_check_state
from alpha_research.qualification.policy import CandidatePolicy, PreferredPolicy
from alpha_research.qualification.pool import evidence_hash
from alpha_research.state.fingerprint import fingerprint_json


class RecordedReviews:
    def __init__(self, store, configuration, account_namespace):
        self._namespace = account_namespace
        self._validity_seconds = configuration.get("review_freshness_seconds", 3600)
        if type(self._validity_seconds) is not int or self._validity_seconds < 1:
            raise ValueError("Invalid current review validity window")
        snapshot = ResearchPolicySnapshot.capture(configuration)
        self._candidate = CandidatePolicy(snapshot)
        self._preferred = PreferredPolicy(snapshot)
        self._store = store

    def feedback(self, cursor=None, limit=10):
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
            items.append(dict(source=row["source"], task_id=row["task_id"], workflow=row["workflow"], batch_ref=row["batch_id"],
                              result_id=row["id"] if row["source"] == "native" else None,
                              items=[dict(sha256=digest, proposal=value, publication=dict(status=row["status"], review_note=row["review_note"]))]))
        next_page = None
        if len(rows) > limit:
            last = rows[limit-1]
            next_page = dict(task_id=last["task_id"], batch_ref=last["batch_id"], source=last["source"], proposal_cursor=last["id"])
        return {"items": items, "next_cursor": next_page}

    def disposition(self, result_id, expected_sha, decision, review_note):
        text_value(review_note, 1200)
        draft = self.advisory_proposal(result_id)
        if draft["proposal_sha256"] != expected_sha or decision not in ("NEEDS_EVIDENCE", "REJECTED"):
            raise ValueError("Invalid feedback decision")
        return self._store.disposition(result_id, {"decision": decision, "review_note": review_note,
                                                  "receipt": draft["observation"]["receipt_sha256"]})

    def advisory_proposal(self, result_id):
        value = self._store.observation(result_id)
        refuse_inline_secrets(value)
        return {"observation": value, "proposal_sha256": fingerprint_json(value)}

    def accept_advisory(self, result_id, *, expected_sha, review_note):
        """Record explicit historical feedback. Never grant a research or qualification decision."""
        text_value(review_note, 1200)
        draft = self.advisory_proposal(result_id)
        if draft["proposal_sha256"] != expected_sha:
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

    def current(self, checks=None, *, pool="all", offset=0, limit=50):
        """Checks come from the trusted evidence verifier, never a Workbench request."""
        if (pool not in {"all", "candidate", "preferred"} or type(offset) is not int or offset < 0
                or type(limit) is not int or not 1 <= limit <= 100):
            raise ValueError("Invalid assessment query")
        records = list(checks or ())
        for item in records:
            if (not isinstance(item, dict) or type(item.get("verified")) is not bool
                    or not {"review_id", "evidence_sha"} <= item.keys()
                    or item.keys() - {"review_id", "evidence_sha", "verified", "valid_until"}):
                raise ValueError("Invalid review evidence")
        return self._store.current(self._candidate.sha256, None if checks is None else records, pool, offset, limit)

    def assess(self, packet, member_no, evidence, *, review_id):
        if packet["status"] != "READ_BACK" or not 1 <= member_no <= len(packet["results"]):
            raise ValueError("Verified original result required")
        index = member_no - 1
        row = packet["results"][index]
        values = evidence.values
        refuse_inline_secrets(values)
        details = values["details"]
        original = packet["readback"]["details"][index]
        if (evidence.alpha_id != row["alpha_id"] or source_properties_digest(details) != source_properties_digest(original)
                or packet["kind"] != evidence.workflow):
            raise ValueError("Assessment does not match the original Alpha")
        gate = self._candidate.evaluate(evidence)
        preferred = self._preferred.evaluate(details, gate["status"])
        ra_pass = ra_correlation_check_state(details) == "pass"
        correlations = (values["correlations"] or {}) if ra_pass else {}
        pairwise = (values["pairwise"] or {}) if ra_pass else {}
        peers = []
        for identity in sorted(set(values["expected_pairwise_ids"] or [])):
            value = pairwise.get(identity)
            peers.append({"peer_alpha_id": identity, "status": "PENDING" if value is None else "MEASURED",
                          "correlation": value, "reason_code": "UNAVAILABLE" if value is None else None})
        local = (values.get("evidence_refs") or {}).get("local_self_correlation")
        if gate["status"] == "CANDIDATE" and evidence.workflow == "regular":
            from alpha_research.qualification.gates import local_self_correlation_state

            if not isinstance(local, dict) or local_self_correlation_state(
                    local, self._candidate.gate_thresholds.get("self_corr_max")) != "pass":
                raise ValueError("Current local self-correlation evidence required")
        pending = gate["status"] in UNRESOLVED_STATUSES
        audit = {"preferred": {k: v for k, v in preferred.items() if k not in {"metrics", "status", "candidate_status"}},
                 "checks": (details.get("is") or {}).get("checks") or [], "gate": gate}
        assessment = {
            "candidate_id": fingerprint_json({"workflow": evidence.workflow, "alpha_id": evidence.alpha_id,
                                              "candidate_ref": evidence.candidate_ref})[:32],
            "candidate_ref": evidence.candidate_ref, "source_ref": evidence.source_ref,
            "candidate_status": "EVALUATION_PENDING" if pending else gate["status"],
            "preferred_status": "PENDING_PREFERRED" if pending else preferred["status"],
            "policy_sha": self._candidate.sha256, "evidence_sha": evidence_hash(
                details, {"platform": correlations, "peers": peers, "local": local}, gate["failures"],
                gate["pending"], gate=gate, preferred=preferred),
            "ra_fail_count": gate.get("ra_fail_count"), "prod_corr": correlations.get("prod"),
            "self_corr": correlations.get("self"), "local_corr": local.get("value") if isinstance(local, dict) else None,
            "audit": audit, **preferred["metrics"],
        }
        checked_at = (values.get("evidence_refs") or {}).get("checked_at")
        validity = None
        if checked_at and not pending and not values.get("external_pending"):
            from datetime import datetime, timedelta

            validity = (datetime.fromisoformat(checked_at) + timedelta(seconds=self._validity_seconds)).isoformat()
        feedback = []
        member = packet["group"]["members"][index]
        if evidence.workflow == "regular":
            settings = packet["group"]["settings"]
            feedback = proposals(
                account_namespace=self._namespace, research_id=packet["research_id"],
                dataset_id=packet["group"]["dataset_id"],
                scope={k: settings[k] for k in ("region", "delay", "universe")},
                source={"receipt_sha256": packet["receipt_sha256"], "request_sha256": packet["request_sha"]},
                observations=[{"alpha_id": row["alpha_id"], "expression": member["payload"]["regular"],
                               "metrics": packet["readback"]["members"][index]["metrics"]}],
                variants=[member["variant"]])
        return self._store.append(row["result_id"], review_id, {
            "alpha_id": evidence.alpha_id, "workflow": evidence.workflow, "assessment": assessment,
            "peers": peers, "evidence": values, "payload": member["payload"], "valid_until": validity},
            batch_id=packet["batch_id"], proposals=feedback)
