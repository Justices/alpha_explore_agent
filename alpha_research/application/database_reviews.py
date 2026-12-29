"""Evaluate collected, account-bound evidence through the existing two policy owners."""

from alpha_research.config import review_freshness_seconds
from alpha_research.domain.optimization import source_properties_digest
from alpha_research.domain.policy import ResearchPolicySnapshot
from alpha_research.knowledge.research_feedback import proposals
from alpha_research.knowledge.intelligence_contracts import KnowledgeKey, proposal, text_value
from alpha_research.domain.inline_secrets import refuse_inline_secrets
from alpha_research.qualification.applicability import classify, projection
from alpha_research.qualification.contracts import UNRESOLVED_STATUSES, QualificationEvidence
from alpha_research.domain.task_execution import TaskStorageError
from alpha_research.simulation.members import verified_readback
from alpha_research.qualification.policy import CandidatePolicy, PreferredPolicy
from alpha_research.qualification.pool import evidence_hash, policy_selection, workflow_policy
from alpha_research.state.fingerprint import fingerprint_json


class RecordedReviews:
    def __init__(self, store, configuration, account_namespace):
        self._namespace = account_namespace
        self._validity_seconds = review_freshness_seconds(configuration)
        snapshot = ResearchPolicySnapshot.capture(configuration)
        self._candidate = CandidatePolicy(snapshot)
        self._preferred = PreferredPolicy(snapshot)
        self._policy = snapshot
        self._policies = policy_selection(snapshot.configuration)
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
        return self._store.current(self._policies, None if checks is None else records, pool, offset, limit)

    @staticmethod
    def requires_attention(row):
        if row.get("preferred_status") == "PREFERRED":
            return True
        if row.get("candidate_status") == "CANDIDATE":
            return row.get("preferred_status") != "NOT_PREFERRED"
        return row.get("candidate_status") not in {
            "METRICS_FAILED", "RA_FAILED", "CORR_REJECTED", "PLATFORM_CHECK_FAILED", "BELOW_THRESHOLD"}

    def basis(self, packet, member_no, *, review_id):
        """Freeze the prior review and case membership before external collection."""
        if (packet["kind"] == "diagnostic" or packet["status"] != "READ_BACK"
                or type(member_no) is not int or not 1 <= member_no <= len(packet["results"])):
            raise ValueError("Review requires a formal readback")
        row = verified_readback(packet)["results"][member_no-1]
        facts = self._store.basis(row["result_id"], review_id, self._policies)
        basis = facts["basis"]
        if (basis["readback_id"] != packet["readback_id"] or basis["tag_receipt_id"] != row["tag_receipt_id"]
                or basis["member_no"] != member_no or basis["group_sha"] != packet["group_sha"]):
            raise TaskStorageError("REVIEW_BASIS_CHANGED")
        return facts

    def first(self, packet, member_no, *, review_id, collect, peers, active):
        """Resolve the immutable first audit separately from today's effective conclusion."""
        facts = self.basis(packet, member_no, review_id=review_id)
        if facts["original"]:
            return {**facts["original"], **facts["effective"]}
        row = packet["results"][member_no-1]
        target = row["result_id"]
        basis = facts["basis"]
        if (basis["previous"] is not None
                or (packet["kind"] == "regular" and basis["peers"] != sorted(set(peers)))):
            raise TaskStorageError("REVIEW_BASIS_CHANGED")
        acquired = collect(packet, member_no-1, self._candidate.gate_thresholds["self_corr_max"], peers, active=active)
        refs = acquired["evidence_refs"]
        refs.update(review_id=str(review_id), workflow=packet["kind"], account_namespace=self._namespace)
        active()
        if "details" in acquired:
            evidence = QualificationEvidence.collect(workflow=packet["kind"], alpha_id=row["alpha_id"],
                candidate_ref=target, source_ref=packet["readback_id"], **acquired)
            self.assess(packet, member_no, evidence, review_id=review_id, basis=basis)
        else:
            self._unavailable(packet, member_no, acquired, review_id, basis)
        saved = self._store.basis(target, review_id, self._policies)
        return {**saved["original"], **saved["effective"]}

    def _unavailable(self, packet, member_no, evidence, review_id, basis):
        evidence = dict(evidence, ppa={"enabled": packet["ppa"] is True})
        refuse_inline_secrets(evidence)
        row = packet["results"][member_no-1]
        candidate = row["result_id"]
        identity = dict(workflow=packet["kind"], alpha_id=row["alpha_id"], candidate_ref=candidate)
        audit = dict(checks=[], preferred={}, gate={"failures": [], "pending": evidence["external_pending"]})
        assessment = dict(candidate_id=fingerprint_json(identity)[:32], candidate_ref=candidate,
            source_ref=packet["readback_id"], candidate_status="EVALUATION_PENDING",
            preferred_status="PENDING_PREFERRED", evidence_sha=fingerprint_json(evidence), audit=audit,
            policy_sha=workflow_policy(self._policy.configuration, packet["kind"]))
        self._store.append(candidate, review_id, dict(alpha_id=row["alpha_id"], workflow=packet["kind"],
            assessment=assessment, basis=basis, peers=[], evidence=evidence, valid_until=None,
            payload=packet["group"]["members"][member_no-1]["payload"]))

    def _verify_round(self, packet, row, evidence, review_id):
        values = evidence.values
        refs, detail = values["evidence_refs"], values["details"]
        expected = dict(result_id=row["result_id"], readback_id=packet["readback_id"],
                        review_id=str(review_id), account_namespace=self._namespace, workflow=packet["kind"])
        if (evidence.candidate_ref != expected["result_id"] or evidence.source_ref != expected["readback_id"]
                or any(refs.get(k) != value for k, value in expected.items())):
            raise TaskStorageError("REVIEW_BASIS_CHANGED")
        pending = refs.get("unresolved")
        if pending == "CURRENT_TAGS_UNVERIFIED" and not refs.get("checked_at"):
            return
        if detail.get("type") == "REGULAR":
            required, tags = row.get("required_tags"), detail.get("tags")
            if (not row.get("tag_receipt_id") or not required or not isinstance(tags, list)
                    or not all(tag in tags for tag in required)):
                raise TaskStorageError("CURRENT_TAGS_UNVERIFIED")
        snapshots = refs.get("snapshots")
        if not isinstance(snapshots, list) or not snapshots:
            raise TaskStorageError("REVIEW_BASIS_CHANGED")
        rule = classify(detail, packet["kind"])
        digest = projection(detail, rule)
        for index, snapshot in enumerate(snapshots):
            if not isinstance(snapshot, dict) or not isinstance(snapshot.get("details"), dict):
                raise TaskStorageError("REVIEW_BASIS_CHANGED")
            observed = snapshot["details"]
            computed = classify(observed, packet["kind"])
            if (not snapshot.get("at") or observed.get("id") != row["alpha_id"]
                    or snapshot.get("applicability") != computed
                    or snapshot.get("digest") != projection(observed, computed)
                    or (snapshot["digest"] != digest and (index == 0 or pending != "REVIEW_FACTS_CHANGED"
                                                          or refs.get("checked_at")))):
                raise TaskStorageError("REVIEW_BASIS_CHANGED")

    def assess(self, packet, member_no, evidence, *, review_id, basis=None):
        if (packet["status"] != "READ_BACK" or type(member_no) is not int
                or not 1 <= member_no <= len(packet["results"])):
            raise ValueError("Verified original result required")
        index = member_no - 1
        row = verified_readback(packet)["results"][index]
        values = evidence.values
        if (not isinstance(basis, dict) or basis.get("result_id") != row["result_id"]
                or not (values.get("evidence_refs") or {}).get("started_at")):
            raise ValueError("Pre-collection review basis and start time required")
        refuse_inline_secrets(values)
        details = values["details"]
        original = packet["readback"]["details"][index]
        if (evidence.alpha_id != row["alpha_id"] or source_properties_digest(details) != source_properties_digest(original)
                or packet["kind"] != evidence.workflow):
            raise ValueError("Assessment does not match the original Alpha")
        self._verify_round(packet, row, evidence, review_id)
        member = packet["group"]["members"][index]
        validation = member["validation"]
        fields = validation.get("fields")
        ppa = {"enabled": packet["ppa"] is True, "expression": member["payload"].get("regular"),
               "operator_count": validation.get("operator_count"),
               "field_count": len(set(fields)) if isinstance(fields, list) and fields else None}
        evidence = QualificationEvidence.collect(workflow=evidence.workflow, alpha_id=evidence.alpha_id,
            candidate_ref=evidence.candidate_ref, source_ref=evidence.source_ref, **dict(values, ppa=ppa))
        values = evidence.values
        gate = self._candidate.evaluate(evidence)
        if (values.get("evidence_refs") or {}).get("unresolved") in {
                "REVIEW_FACTS_CHANGED", "CURRENT_TAGS_UNVERIFIED"}:
            gate["status"] = "EVALUATION_PENDING"
        preferred = self._preferred.evaluate(details, gate["status"])
        ra_pass = gate["applicability"]["state"] == "pass"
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

            thresholds = self._candidate.gate_thresholds
            if not isinstance(local, dict) or local_self_correlation_state(
                    local, thresholds.get("self_corr_max")) != "pass":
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
            "ppa_eligible": {"PASS": True, "FAIL": False}.get(gate.get("ppa_eligibility", {}).get("status")),
            "policy_sha": workflow_policy(self._policy.configuration, packet["kind"]),
            "evidence_sha": evidence_hash(
                details, {"platform": correlations, "peers": peers, "local": local,
                          "evidence_refs": values.get("evidence_refs")}, gate["failures"],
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
            "basis": basis,
            "peers": peers, "evidence": values, "payload": member["payload"], "valid_until": validity},
            batch_id=packet["batch_id"], proposals=feedback)
