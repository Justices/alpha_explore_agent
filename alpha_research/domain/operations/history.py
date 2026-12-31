"""Index and identify completed Regular backtests independently of live submission keys."""

from alpha_research.simulation.platform_cache import platform_fingerprint, submission_key

from .common import Facts, Records, digest, encoded, require
from .simulation_facts import members


def _fingerprint_field(domain):
    return "history_fingerprint" if domain == "PLATFORM_REGULAR" else "local_fingerprint"


def register_history(db: Records, unit, domain, source):
    field = _fingerprint_field(domain)
    expressions = members(db, unit["unit_id"])
    require(len(expressions) == unit["member_count"])
    for member in expressions:
        require(member[field] is not None)
        key = dict(domain_key=domain, contract="backtest_v2", fingerprint=member[field])
        if not db.fingerprints.exists(**key):
            db.fingerprints.add(**key, intent_id=unit["intent_id"], source_id=source,
                      observed_at=db.now())


def history_matches(db: Facts, workspace, expressions):
    """Retain every matching member and its account-scoped source in plan order."""
    matches = []
    for domain in ("PLATFORM_REGULAR", "WORKSPACE:" + workspace):
        field = _fingerprint_field(domain)
        keys = [m[field] for m in expressions if m[field] is not None]
        if not keys:
            continue
        rows = {r["fingerprint"]: r for r in db.fingerprints.find(contract="backtest_v2",
                                                      domain_key=domain, fingerprint=keys)}
        for member in expressions:
            source = rows.get(member[field])
            if source:
                matches.append(dict(member_no=member["member_no"], key_sha=member["key_sha"],
                                    domain_key=domain, fingerprint=member[field],
                                    source_id=source["source_id"], intent_id=source["intent_id"]))
    return matches


def verify_sources(db: Facts, matches):
    """A fingerprint alone blocks delivery. Closing a group also requires its completion evidence."""
    for match in matches:
        source, intent = match["source_id"], match["intent_id"]
        platform = match["domain_key"] == "PLATFORM_REGULAR"
        if intent is None:
            require(platform and db.evidence.exists(evidence_id=source, owner_kind="account",
                                           owner_id=db.account_id, kind="history_sync"))
            require(any(row["fingerprint"] == match["fingerprint"] and row["key_sha"] == match["key_sha"]
                        for row in db.doc(source)["entries"]))
            continue
        unit = db.intents.require(intent_id=intent, effective_type="REGULAR")
        field = _fingerprint_field(match["domain_key"])
        require(db.expressions.exists(unit_id=unit["unit_id"], key_sha=match["key_sha"],
                          **{field: match["fingerprint"]}))
        if platform:
            post = db.attempts.require(intent_id=intent, status="COMPLETE", settlement_id=source)
            require(db.evidence.exists(evidence_id=source, owner_kind="submission_attempt",
                              owner_id=post["attempt_id"], kind="simulation_complete"))
        else:
            require(unit["status"] == "READ_BACK" and unit["readback_id"] == source
                    and db.evidence.exists(evidence_id=source, owner_kind="intent",
                                  owner_id=intent, kind="readback"))


def index_history(db: Records, origin, namespace, scan):
    require(db.accounts.exists(source_type="LIVE", origin=origin, account_namespace=namespace), "DATABASE_ACCESS_DENIED")
    require(set(scan["scanned"]) == {"IS", "OS"} and scan["eligible"] == len(scan["entries"]))
    require(sum(scan["scanned"].values()) == scan["eligible"] + scan["skipped"] + scan["duplicate_across_stages"])
    entries = {}
    for entry in scan["entries"]:
        payload = entry["payload"]
        require(entry["stage"] in ("IS", "OS") and payload["type"] == "REGULAR")
        key = platform_fingerprint(payload)
        entries.setdefault(key, dict(entry, fingerprint=key, key_sha=submission_key(payload)))
    summary = {k: v for k, v in scan.items() if k != "entries"}
    scope = dict(domain_key="PLATFORM_REGULAR", contract="backtest_v2")
    indexed, keys = 0, sorted(entries)
    for start in range(0, len(keys), 1000):
        chunk = keys[start:start + 1000]
        known = {h["fingerprint"] for h in db.fingerprints.find(**scope, fingerprint=chunk,
                                                   columns=("fingerprint",))}
        fresh = [key for key in chunk if key not in known]
        if not fresh:
            continue
        proof = db.proof("account", db.account_id, "history:" + digest(encoded(fresh)), "history_sync",
                         dict(origin=origin, account_namespace=namespace, cutoff=scan["cutoff"],
                              scanned=scan["scanned"], entries=[entries[key] for key in fresh]))
        observed = db.now()
        db.fingerprints.add_many([
            dict(scope, fingerprint=key, source_id=proof, observed_at=observed) for key in fresh
        ])
        indexed += len(fresh)
    return dict(summary, indexed=indexed, status="PARTIAL" if scan["unresolved"] else "complete")
