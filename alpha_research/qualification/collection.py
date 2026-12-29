"""Order the evidence calls for one authorized review. No storage or HTTP in this module."""

from alpha_research.domain.optimization import source_properties_digest
from alpha_research.domain.platform_failures import PlatformError
from alpha_research.qualification.applicability import classify, projection
from alpha_research.qualification.comparators import native_comparator_ids
from alpha_research.qualification.gates import local_self_correlation_state, parse_correlations


def collect_round(packet, member, limit, peers, *, alpha, submitted, reader, now, active, retain):
    row = packet["results"][member]
    identity = row["alpha_id"]
    original = packet["readback"]["details"][member]
    workflow = packet["kind"]
    started = now()
    references = dict(started_at=started, readback_id=packet["readback_id"], result_id=row["result_id"],
                      snapshots=[], pnl=retain)
    facts = dict(expected_pairwise_ids=peers, evidence_refs=references)

    def pending(code):
        references["unresolved"] = code
        facts["external_pending"] = [code]
        references.pop("checked_at", None)
        return facts

    def verify(detail):
        active()
        rule = classify(detail, workflow)
        digest = projection(detail, rule)
        references["snapshots"].append(dict(at=now(), details=detail, applicability=rule, digest=digest))
        if digest != references["snapshots"][0]["digest"]:
            pending("REVIEW_FACTS_CHANGED")
            raise PlatformError("Review facts changed")
        return rule["state"]

    active()
    try:
        details = alpha(identity)
    except PlatformError:
        return pending("ALPHA_READ_UNAVAILABLE")
    if not isinstance(details, dict):
        return pending("ALPHA_READ_UNAVAILABLE")
    if details.get("id") != identity:
        raise ValueError("Review subject changed")
    if source_properties_digest(details) != source_properties_digest(original):
        references["mismatched_details"] = details
        return pending("ALPHA_DEFINITION_CHANGED")
    facts["details"] = details
    if details.get("type") == "REGULAR":
        required = row.get("required_tags")
        if (not row.get("tag_receipt_id") or not required or not isinstance(details.get("tags"), list)
                or not all(tag in details["tags"] for tag in required)):
            return pending("CURRENT_TAGS_UNVERIFIED")
    state = verify(details)
    if state != "pass":
        if state == "fail" and not references["snapshots"][0]["applicability"]["pending"]:
            references["checked_at"] = started
        return facts
    reader.bind_round(verify, active)
    raw = {}
    try:
        if workflow == "regular":
            args = dict(alpha_id=identity, batch_id=packet["batch_id"], self_corr_max=limit,
                        contender_ids=peers)
            local = reader.check_local(args)
            references["local_self_correlation"] = local
            if references.get("unresolved"):
                return facts
            if local_self_correlation_state(local, limit) == "pass":
                active()
                raw = reader.check_platform(args)
        else:
            active()
            try:
                peers = sorted(set(peers) | set(native_comparator_ids(submitted(), identity, details)))
            except (PlatformError, ValueError):
                return pending("pairwise_universe_unavailable")
            facts["expected_pairwise_ids"] = peers
            active()
            verify(alpha(identity))
            raw = reader.correlations(identity, peers)
    except PlatformError:
        return pending(references.get("unresolved", "CORRELATIONS_UNAVAILABLE"))
    parsed = parse_correlations(raw, peers)
    references.update(checked_at=started, platform=raw)
    facts.update(pairwise=parsed.pop("pairwise"), correlations=parsed)
    return facts
